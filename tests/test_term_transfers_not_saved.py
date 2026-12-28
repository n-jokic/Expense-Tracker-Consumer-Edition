"""Locking money of a goal in a term deposit, or releasing it, is not a
withdrawal or a deposit (NJO-69)."""
from datetime import date, timedelta

import pandas as pd

import db
from finance import without_term_transfers
from gamification import get_earned_milestones
from services import commands
from services.finance_queries import savings_projection

TODAY = date.today()


def _deposit(desktop, amount, day=TODAY):
    db.add_savings(desktop.user_id, {
        "date": day, "goal_name": "Car", "target_eur": 5000.0, "deposited": amount,
        "currency": "EUR", "deposited_eur": amount, "interest_rate": 0.0, "notes": ""})


def _open_term(desktop, amount, day=TODAY):
    result = commands.open_term_from_goal(
        desktop.user_id, "Car", name="Lock", amount_eur=amount, annual_rate=5.0,
        start_date=day, maturity_date=day + timedelta(days=30), target_eur=5000.0)
    return result.affected_ids[0]


def _overview(desktop):
    view = desktop.get("/home/overview")
    return view["saved_eur"], view["after_funding_eur"], view["savings_rate_pct"]


def test_opening_and_settling_a_term_keep_saved(desktop):
    db.add_income(desktop.user_id, {"date": TODAY, "source": "Job", "income_type": "Salary",
                                    "actual": 1000.0, "currency": "EUR", "actual_eur": 1000.0})
    _deposit(desktop, 200.0)
    before = _overview(desktop)
    assert before == (200, 800, 20)
    term = _open_term(desktop, 150.0)
    assert _overview(desktop) == before
    assert desktop.get("/home/charts?period=current")["monthly_trend"][0]["savings_eur"] == 200
    records = desktop.get("/plan/savings/entries")
    assert records["saved_this_year_eur"] == 200
    assert records["goals"][0]["average_entry_eur"] == 200
    commands.settle_term_account(desktop.user_id, term, realized_interest_eur=0.0, payout_date=TODAY)
    assert _overview(desktop) == before
    # The money still moves between the goal and the term.
    assert db.get_savings(desktop.user_id)["deposited_eur"].tolist() == [200, -150, 150]


def test_goal_date_ignores_the_locked_money(desktop):
    for months in (3, 2, 1):
        _deposit(desktop, 100.0, (pd.Timestamp(TODAY) - pd.DateOffset(months=months)).date())
    _open_term(desktop, 150.0, TODAY - timedelta(days=5))
    projection = savings_projection(db.get_savings(desktop.user_id), "Car")
    assert projection["current_balance"] == 150
    # The first deposit is not part of the rate: (5000 - 150) / 100.
    assert projection["months_to_goal"] == 49


def test_a_locked_goal_keeps_the_savings_badge(desktop):
    _deposit(desktop, 120.0)
    _open_term(desktop, 100.0)
    empty = pd.DataFrame()
    earned = get_earned_milestones(empty, empty, db.get_savings(desktop.user_id), empty)
    assert "saver_100" in {badge["id"] for badge in earned}


def test_interest_and_own_entries_stay():
    frame = pd.DataFrame([
        {"notes": "Term opened: A (0a1b2c3d)", "settlement_ref": None, "keep": False},
        {"notes": "Opening term allocation: A", "settlement_ref": None, "keep": False},
        {"notes": "edited", "settlement_ref": "term-edit:t:1", "keep": False},
        {"notes": "edited", "settlement_ref": "term-settle:t:p", "keep": False},
        {"notes": "Term interest: A", "settlement_ref": "term-settle:t:i", "keep": True},
        {"notes": "Car bought", "settlement_ref": "wishlist-buy:x", "keep": True},
        {"notes": None, "settlement_ref": None, "keep": True}])
    assert list(without_term_transfers(frame).index) == list(frame.index[frame["keep"]])
