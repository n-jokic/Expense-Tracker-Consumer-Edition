"""Budget progress compares like with like (NJO-68).

An overall monthly budget is compared with all spending. Without one, the
category budgets are compared with the spending in those categories only.
"""
from __future__ import annotations

from datetime import date

import pytest

import db
from services import finance_queries as fq


@pytest.fixture()
def user(desktop):
    uid = desktop.user_id
    db.add_budget(uid, {"year": 2026, "month": 8, "category": "Food",
                        "subcategory": "", "budgeted_eur": 200})
    for category, amount in (("Food", 50), ("Housing", 700)):
        db.add_expense(uid, {"date": date(2026, 8, 5), "category": category,
                             "description": "x", "amount_eur": amount})
    return uid


def _progress(desktop, period):
    kpis = desktop.get(f"/home?period={period}")["kpis"]
    return next(item["value"] for item in kpis if item["key"] == "plan_progress")


def test_category_budgets_count_only_their_own_spending(desktop, user):
    summary = fq.get_expense_summary(user, "2026-08")
    assert summary["spent_eur"] == 750.0
    assert summary["budget_total_eur"] == 200.0
    assert summary["budget_spent_eur"] == 50.0
    assert summary["budget_remaining_eur"] == 150.0
    assert _progress(desktop, "2026-08") == 0.25
    plan = desktop.get("/plan?period=2026-08")
    assert (plan["budget_total_eur"], plan["budget_spent_eur"],
            plan["budget_remaining_eur"]) == (200.0, 50.0, 150.0)


def test_overall_budget_counts_all_spending(desktop, user):
    db.save_settings(user, {"monthly_budget": 1000})
    summary = fq.get_expense_summary(user, "2026-08")
    assert summary["budget_total_eur"] == 1000.0
    assert summary["budget_spent_eur"] == 750.0
    assert summary["budget_remaining_eur"] == 250.0
    assert _progress(desktop, "2026-08") == 0.75
    # Two months have twice the budget.
    assert _progress(desktop, "2026-08-01..2026-09-30") == 0.375


def test_no_budget_is_not_overspent(desktop, user):
    summary = fq.get_expense_summary(user, "2026-07")
    assert summary["budget_total_eur"] == 0.0
    assert summary["budget_remaining_eur"] == 0.0
    db.add_expense(user, {"date": date(2026, 9, 5), "category": "Food",
                          "description": "x", "amount_eur": 30})
    assert fq.get_expense_summary(user, "2026-09")["budget_remaining_eur"] == 0.0
    assert _progress(desktop, "2026-09") == 0.0
