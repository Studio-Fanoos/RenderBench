from decimal import Decimal

import pytest

from renderbench.budget import (
    IMAGE_BUILD_ALLOWANCE_USD,
    SLACK_S,
    BudgetError,
    BudgetStop,
    GroupCost,
    Ledger,
    check_paid_gate,
    parse_budget,
    preflight,
)


def test_free_backend_always_allowed():
    assert check_paid_gate(backend_is_paid=False, paid_flag=False, budget=None).allowed


def test_paid_backend_refused_without_flag():
    gate = check_paid_gate(backend_is_paid=True, paid_flag=False, budget="1.00")
    assert not gate.allowed
    assert "--paid" in gate.reason


def test_paid_backend_refused_without_budget():
    gate = check_paid_gate(backend_is_paid=True, paid_flag=True, budget=None)
    assert not gate.allowed
    assert "--budget" in gate.reason


def test_paid_backend_allowed_with_flag_and_budget():
    gate = check_paid_gate(backend_is_paid=True, paid_flag=True, budget="0.50")
    assert gate.allowed
    assert gate.budget_usd == Decimal("0.50")


def test_large_budget_needs_confirmation():
    assert not check_paid_gate(True, True, "100").allowed
    assert check_paid_gate(True, True, "100", confirm_budget=True).allowed
    assert check_paid_gate(True, True, "25").allowed


def test_dry_run_never_needs_money_flags():
    assert check_paid_gate(True, False, None, dry_run=True).allowed


@pytest.mark.parametrize("value", ["0", "-1", "abc", "NaN", "Infinity", "0.00001"])
def test_bad_budgets(value):
    with pytest.raises(BudgetError):
        parse_budget(value)


def _group(i=0, n=3, rate="0.001", base=150.0, startup=120.0, scaledown=2.0):
    return GroupCost(i, n, Decimal(rate), base, startup, scaledown)


def test_worst_case_per_group_by_hand():
    g = _group()
    # startup 120 + (150 + 4 x 60) + slack 10 + scaledown 2 = 522 s at 0.001 USD/s
    assert g.timeout_s(60) == 390
    assert g.worst(60) == Decimal("0.5220")
    assert SLACK_S == 10


def test_preflight_fits_without_change():
    pf = preflight([_group()], Decimal("1.00"), 60)
    assert pf.ok and not pf.lowered and pf.task_timeout_s == 60
    assert pf.worst_total_usd == Decimal("0.5220") + IMAGE_BUILD_ALLOWANCE_USD


def test_preflight_lowers_task_timeout_to_fit():
    pf = preflight([_group(), _group(1)], Decimal("0.90"), 600)
    assert pf.ok and pf.lowered and 30 <= pf.task_timeout_s < 600
    assert pf.worst_total_usd <= Decimal("0.90")
    bigger = preflight([_group(), _group(1)], Decimal("0.90"), pf.task_timeout_s + 1)
    assert bigger.lowered  # one second more would not have fitted


def test_preflight_refuses_below_minimum_timeout():
    pf = preflight([_group(rate="0.01")], Decimal("0.50"), 600)
    assert not pf.ok
    assert "minimum task timeout" in pf.reason and "0.50" in pf.reason


def test_ledger_reserves_and_stops():
    costs = {0: Decimal("0.10"), 1: Decimal("0.10")}
    ledger = Ledger(
        Decimal("0.30"),
        {0: Decimal("0.12"), 1: Decimal("0.12"), 2: Decimal("0.12")},
        lambda i, rt: costs.get(i, Decimal("0.2")),
        allowance=Decimal("0.02"),
    )
    ledger.reserve(0)
    ledger.reserve(1)  # 0.02 + 0.12 + 0.12 = 0.26
    with pytest.raises(BudgetStop):
        ledger.reserve(2)  # 0.38 > 0.30
    ledger.settle(0, 5.0)
    ledger.settle(1, 5.0)  # spent 0.22
    with pytest.raises(BudgetStop):
        ledger.reserve(2)  # 0.22 + 0.12 = 0.34
    assert ledger.spent == Decimal("0.22") and not ledger.in_flight
