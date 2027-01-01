from decimal import Decimal

import pytest

from renderbench.budget import BudgetError, check_paid_gate, parse_budget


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
