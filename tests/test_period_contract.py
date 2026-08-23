from datetime import date

import pandas as pd
import pytest

from domain.periods import Period, custom_period, month_period, month_weights, quarter_period, year_period
from services import finance_queries as fq


def test_period_constructors_use_one_half_open_contract():
    assert month_period("2026-02") == Period(date(2026, 2, 1), date(2026, 3, 1))
    assert quarter_period(2026, 4) == Period(date(2026, 10, 1), date(2027, 1, 1))
    assert year_period(2026) == Period(date(2026, 1, 1), date(2027, 1, 1))
    assert custom_period(date(2026, 2, 1), date(2026, 2, 2)).contains(date(2026, 2, 1))
    assert not custom_period(date(2026, 2, 1), date(2026, 2, 2)).contains(date(2026, 2, 2))
    with pytest.raises(ValueError):
        quarter_period(2026, 5)
    with pytest.raises(ValueError):
        Period(date(2026, 2, 1), date(2026, 2, 1))


def test_partial_month_budgets_are_prorated_before_aggregation():
    period = Period(date(2026, 1, 16), date(2026, 2, 15))
    budgets = pd.DataFrame([
        {"year": 2026, "month": 1, "category": "Food", "subcategory": "", "budgeted_eur": 310.0},
        {"year": 2026, "month": 2, "category": "Food", "subcategory": "", "budgeted_eur": 280.0},
    ])

    assert month_weights(period) == [(2026, 1, 16 / 31), (2026, 2, 14 / 28)]
    assert fq.effective_category_budgets_for_period(budgets, period) == {"Food": 300.0}


def test_spending_comparison_excludes_the_next_period_boundary(monkeypatch):
    expenses = pd.DataFrame({
        "date": pd.to_datetime(["2026-01-31", "2026-02-01"]),
        "amount_eur": [10.0, 99.0],
        "category": ["Food", "Food"],
        "description": ["January", "February"],
    })
    monkeypatch.setattr(fq.db, "get_expenses", lambda _user_id: expenses)

    result = fq.compare_spending_periods(
        1,
        fq.Period(date(2026, 1, 1), date(2026, 2, 1)),
        fq.Period(date(2025, 12, 1), date(2026, 1, 1)),
    )

    assert result.total_a_eur == 10.0
    assert result.transactions_a == 1
