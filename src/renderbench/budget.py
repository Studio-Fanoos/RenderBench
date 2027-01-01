"""Budget rules for paid backends (DESIGN.md section 7.4).

Three layers: the gate (may this run spend money at all), the preflight (the run's worst
case, with the platform time limits that make it a bound, must fit the budget) and the
ledger (checked before each group is dispatched, using measured costs of finished groups).

What is guaranteed is RenderBench's own estimate, not the invoice: see section 7.4.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_UP, Decimal, InvalidOperation

CONFIRM_ABOVE_USD = Decimal("25")
SLACK_S = 10.0  # Modal: functions "may run a handful of seconds longer" than their timeout
MIN_TASK_TIMEOUT_S = 30.0
IMAGE_BUILD_ALLOWANCE_USD = Decimal("0.02")
CENT = Decimal("0.0001")


class BudgetError(ValueError):
    pass


@dataclass(frozen=True)
class PaidGate:
    allowed: bool
    reason: str
    budget_usd: Decimal | None


def parse_budget(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        budget = Decimal(value)
    except InvalidOperation as exc:
        raise BudgetError(f"budget is not a number: {value!r}") from exc
    if not budget.is_finite() or budget <= 0:
        raise BudgetError("budget must be a positive amount in USD")
    if budget.as_tuple().exponent < -4:  # type: ignore[operator]
        raise BudgetError("budget has more than 4 decimals")
    return budget


def check_paid_gate(
    backend_is_paid: bool,
    paid_flag: bool,
    budget: str | None,
    confirm_budget: bool = False,
    dry_run: bool = False,
) -> PaidGate:
    """Decide whether a run may spend money.

    A paid backend needs both the explicit ``--paid`` flag and a ``--budget``. Budgets above
    ``CONFIRM_ABOVE_USD`` also need ``--confirm-budget``. A dry run never spends money and
    is always allowed. Free backends are always allowed.
    """
    parsed = parse_budget(budget)
    if not backend_is_paid:
        return PaidGate(True, "backend is free", parsed)
    if dry_run:
        return PaidGate(True, "dry run: nothing is submitted", parsed)
    if not paid_flag:
        return PaidGate(False, "paid backend: add --paid and --budget USD to run for real", parsed)
    if parsed is None:
        return PaidGate(False, "paid backend: --budget USD is required with --paid", None)
    if parsed > CONFIRM_ABOVE_USD and not confirm_budget:
        return PaidGate(
            False, f"budget above {CONFIRM_ABOVE_USD} USD needs --confirm-budget (typo guard)", parsed
        )
    return PaidGate(True, f"paid run allowed up to {parsed} USD", parsed)


@dataclass(frozen=True)
class GroupCost:
    """What one container group may cost at most: rate times every second it can be billed."""

    index: int
    n_tasks: int
    rate_per_s: Decimal  # GPU + CPU + memory, per second
    base_timeout_s: float  # execution limit without the per-task part
    startup_timeout_s: float
    scaledown_s: float

    def timeout_s(self, task_timeout: float) -> float:
        return self.base_timeout_s + (self.n_tasks + 1) * task_timeout  # +1: the warm-up frame

    def worst(self, task_timeout: float) -> Decimal:
        seconds = self.startup_timeout_s + self.timeout_s(task_timeout) + SLACK_S + self.scaledown_s
        return (self.rate_per_s * Decimal(str(seconds))).quantize(CENT, rounding=ROUND_UP)


@dataclass
class Preflight:
    ok: bool
    task_timeout_s: float
    requested_task_timeout_s: float
    worst_by_group: dict[int, Decimal] = field(default_factory=dict)
    allowance_usd: Decimal = IMAGE_BUILD_ALLOWANCE_USD
    worst_total_usd: Decimal = Decimal(0)
    reason: str = ""

    @property
    def lowered(self) -> bool:
        return self.task_timeout_s < self.requested_task_timeout_s


def preflight(
    groups: list[GroupCost],
    budget: Decimal,
    task_timeout: float,
    allowance: Decimal = IMAGE_BUILD_ALLOWANCE_USD,
) -> Preflight:
    """Check the run's worst case against the budget; lower the task timeout to fit if needed.

    The worst case is linear in the task timeout, ``A + B * t``, so the largest timeout that
    fits is solved directly. Below ``MIN_TASK_TIMEOUT_S`` the run is refused with the numbers.
    """

    def total(t: float) -> Decimal:
        return sum((g.worst(t) for g in groups), Decimal(0)) + allowance

    if total(task_timeout) <= budget:
        t = task_timeout
    else:
        fixed = total(0.0)
        per_s = sum((g.rate_per_s * (g.n_tasks + 1) for g in groups), Decimal(0))
        room = budget - fixed
        t = math.floor(float(room / per_s)) if per_s > 0 and room > 0 else 0.0
        while t >= MIN_TASK_TIMEOUT_S and total(t) > budget:  # rounding of cents per group
            t -= 1
        t = min(float(t), task_timeout)
        if t < MIN_TASK_TIMEOUT_S:
            need = total(MIN_TASK_TIMEOUT_S)
            return Preflight(
                False,
                task_timeout,
                task_timeout,
                {g.index: g.worst(MIN_TASK_TIMEOUT_S) for g in groups},
                allowance,
                need,
                f"worst case is {need} USD even with the minimum task timeout of "
                f"{MIN_TASK_TIMEOUT_S:.0f} s; budget is {budget} USD. Use fewer frames, configs or "
                "repeats, a cheaper GPU, or a larger budget.",
            )
    worst = {g.index: g.worst(t) for g in groups}
    return Preflight(True, float(t), task_timeout, worst, allowance, total(t), "")


class BudgetStop(Exception):
    """The ledger has no room for the next group."""


class Ledger:
    """Checked before every dispatch: spent + worst(in flight) + worst(next) <= budget.

    ``spent`` starts at the image build allowance and grows by the measured (estimated) cost
    of each finished group. Thread-safe, because the Modal backend dispatches in parallel.
    """

    def __init__(
        self,
        budget: Decimal,
        worst_by_group: dict[int, Decimal],
        cost_of: Callable[[int, float], Decimal],
        allowance: Decimal = IMAGE_BUILD_ALLOWANCE_USD,
    ):
        self.budget = budget
        self.worst = worst_by_group
        self.cost_of = cost_of
        self.spent = allowance
        self.in_flight: dict[int, Decimal] = {}
        self._lock = threading.Lock()

    def reserve(self, index: int) -> None:
        with self._lock:
            need = self.spent + sum(self.in_flight.values(), Decimal(0)) + self.worst[index]
            if need > self.budget:
                raise BudgetStop(f"group {index} would need up to {need} USD of a {self.budget} USD budget")
            self.in_flight[index] = self.worst[index]

    def settle(self, index: int, roundtrip_s: float) -> Decimal:
        cost = self.cost_of(index, roundtrip_s)
        with self._lock:
            self.in_flight.pop(index, None)
            self.spent += cost
        return cost


__all__ = [
    "BudgetError",
    "BudgetStop",
    "CONFIRM_ABOVE_USD",
    "GroupCost",
    "IMAGE_BUILD_ALLOWANCE_USD",
    "Ledger",
    "MIN_TASK_TIMEOUT_S",
    "PaidGate",
    "Preflight",
    "SLACK_S",
    "check_paid_gate",
    "parse_budget",
    "preflight",
]
