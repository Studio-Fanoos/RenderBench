"""Budget rules for paid backends.

Phase 1 holds the gate that decides whether a paid run may start at all. The preflight
worst-case calculation and the running ledger (DESIGN.md section 7.4) follow in phase 2.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

CONFIRM_ABOVE_USD = Decimal("25")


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


__all__ = ["BudgetError", "CONFIRM_ABOVE_USD", "PaidGate", "check_paid_gate", "parse_budget"]
