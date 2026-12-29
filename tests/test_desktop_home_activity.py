from datetime import date, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

import db
from auth import hash_password
from domain.errors import http_error, unexpected_error, validation_error
from domain.money import NEAR_LIMIT_THRESHOLD, SAVINGS_GOAL_PCT, SAVINGS_TARGET_PCT
from server.desktop.home_activity import (
    HomeChartsResponse,
    register_home_activity_routes,
)
from server.desktop.insights import register_insights_routes


@pytest.fixture()
def users():
    db.init_db()
    ids = [
        db.create_user(f"home_api_{i}", f"home_api_{i}@example.test",
                       hash_password("test1234"), f"Home API {i}")
        for i in (1, 2)
    ]
    try:
        yield ids
    finally:
        for user_id in ids:
            db.delete_user_account(user_id)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    # Same envelope wiring as server/desktop/app.create_app so error codes
    # asserted here are the ones the real desktop app emits.
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(HTTPException, http_error)
    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(Exception, unexpected_error)
    register_home_activity_routes(app, lambda: {"user_id": user_id})
    # /insights shares _period() with the routes above; its period-overflow
    # regression lives here because tests/test_desktop_insights.py belongs to
    # another in-flight slice (backlog #50).
    register_insights_routes(app, lambda: {"user_id": user_id},
                             lambda: {"user_id": user_id})
    return TestClient(app)


def test_home_is_user_scoped_and_has_bounded_kpis(users):
    first, second = users
    db.add_expense(first, {"date": date.today(), "category": "Food",
                           "description": "private", "amount_eur": 12})
    db.add_expense(second, {"date": date.today(), "category": "Food",
                            "description": "other", "amount_eur": 99})

    with _client(first) as client:
        response = client.get("/api/web/v1/home")

    assert response.status_code == 200
    body = response.json()
    assert len(body["kpis"]) <= 4
    assert {item["key"] for item in body["kpis"]} == {
        "safe_to_spend", "income", "expenditure", "plan_progress",
    }
    assert body["period"]["start"]
    assert body["recent_activity"][0]["description"] == "private"
    assert all(row["description"] != "other" for row in body["recent_activity"])
    assert len(body["attention_items"]) <= 3


def test_expenses_bound_limit_and_filter_period_and_category(users):
    user_id = users[0]
    for index in range(4):
        db.add_expense(user_id, {"date": date(2025, 6, index + 1),
                                 "category": "Food" if index < 3 else "Travel",
                                 "description": str(index), "amount_eur": index + 1})

    with _client(user_id) as client:
        response = client.get("/api/web/v1/activity/expenses",
                              params={"period": "2025-06", "category": "food", "limit": 2})
        too_large = client.get("/api/web/v1/activity/expenses", params={"limit": 501})

    assert response.status_code == 200
    assert response.json()["count"] == 2
    assert all(row["category"] == "Food" for row in response.json()["expenses"])
    assert too_large.status_code == 422


def test_empty_activity_is_a_clean_typed_state(users):
    with _client(users[0]) as client:
        body = client.get("/api/web/v1/activity/expenses",
                          params={"period": "2099-01"}).json()

    assert body == {"count": 0, "total_eur": 0.0, "expenses": [],
                    "period": {"start": "2099-01-01", "end_exclusive": "2099-02-01"}}


def test_invalid_period_uses_envelope_code_and_keeps_the_reason(users):
    with _client(users[0]) as client:
        home = client.get("/api/web/v1/home", params={"period": "not-a-month"})
        activity = client.get("/api/web/v1/activity/expenses",
                              params={"period": "13-99"})

    for response in (home, activity):
        assert response.status_code == 422
        body = response.json()
        assert body["error"]["code"] == "PERIOD_INVALID"
        assert body["error"]["message"]
        assert body["error"]["details"] is None


# ── period overflow at date.max (backlog #50) ────────────────────────────────

# "9999-12" is the only month grammar whose end-of-month arithmetic
# (domain/periods.py:62) crosses date.max and raises OverflowError instead of
# ValueError; the whitespace-padded variant proves the rejection survives
# month_period's strip/lower normalization. "9999-Q4" is the chart grammar's
# date.max boundary (quarter_period builds date(10000, 1, 1) -> ValueError).
_DATE_MAX_OVERFLOW_CASES = [
    ("/api/web/v1/insights", "9999-12"),
    ("/api/web/v1/insights", " 9999-12 "),
    ("/api/web/v1/home", "9999-12"),
    ("/api/web/v1/home", " 9999-12 "),
    ("/api/web/v1/activity/expenses", "9999-12"),
    ("/api/web/v1/activity/expenses", " 9999-12 "),
    # /home/charts already converts the overflow inside parse_chart_period
    # (services/finance_queries.py:751-756) — pinned here for parity across
    # every period-taking route.
    ("/api/web/v1/home/charts", "9999-12"),
    ("/api/web/v1/home/charts", " 9999-12 "),
    ("/api/web/v1/home/charts", "9999-Q4"),
]


@pytest.mark.parametrize(("route", "period"), _DATE_MAX_OVERFLOW_CASES)
def test_period_overflow_at_date_max_maps_to_period_invalid(users, route, period):
    # Backlog #50: month_bounds("9999-12") raises OverflowError, which _period
    # used to let leak as a 500 INTERNAL_ERROR on every route sharing it.
    # All of them must return the 422 PERIOD_INVALID envelope instead (R1).
    with _client(users[0]) as client:
        response = client.get(route, params={"period": period})

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["error"]["code"] == "PERIOD_INVALID"
    assert body["error"]["message"]
    assert body["error"]["details"] is None


# ── GET /api/web/v1/home/charts (Wave 5B-1) ──────────────────────────────────

_CHARTS = "/api/web/v1/home/charts"


def _expense(uid, d, category, amount, description="x"):
    db.add_expense(uid, {"date": d, "category": category, "description": description,
                         "amount": amount, "currency": "EUR", "amount_eur": amount})


def _income(uid, d, amount):
    db.add_income(uid, {"date": d, "source": "Salary", "income_type": "Salary",
                        "budgeted": amount, "budgeted_eur": amount, "actual": amount,
                        "actual_eur": amount, "currency": "EUR", "notes": ""})


def _deposit(uid, d, goal, amount):
    db.add_savings(uid, {"date": d, "goal_name": goal, "target_eur": 0.0,
                         "deposited": amount, "currency": "EUR",
                         "deposited_eur": amount, "interest_rate": 0.0, "notes": ""})


def test_charts_period_grammar_matrix(users):
    user_id = users[0]
    today = date.today()
    next_month = lambda d: (d.replace(day=28) + timedelta(days=4)).replace(day=1)  # noqa: E731
    last_first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    cases = {
        "current": (today.replace(day=1), next_month(today)),
        "last": (last_first, next_month(last_first)),
        "2026-03": (date(2026, 3, 1), date(2026, 4, 1)),
        "2026-Q2": (date(2026, 4, 1), date(2026, 7, 1)),
        "2025": (date(2025, 1, 1), date(2026, 1, 1)),
        "2026-01-10..2026-02-09": (date(2026, 1, 10), date(2026, 2, 10)),
    }
    with _client(user_id) as client:
        default = client.get(_CHARTS).json()
        assert default["period"] == {
            "start": today.replace(day=1).isoformat(),
            "end_exclusive": next_month(today).isoformat(),
        }
        for spec, (start, end) in cases.items():
            body = client.get(_CHARTS, params={"period": spec}).json()
            assert body["period"] == {"start": start.isoformat(),
                                      "end_exclusive": end.isoformat()}, spec


def test_charts_reject_invalid_periods_with_envelope_code(users):
    with _client(users[0]) as client:
        for spec in ("bogus", "2026-13", "2026-Q5", "13-99", "26",
                     "2026-02-10..2026-02-09", "2026-01-01..", "9999-12-30..9999-12-31"):
            response = client.get(_CHARTS, params={"period": spec})
            assert response.status_code == 422, spec
            body = response.json()
            assert body["error"]["code"] == "PERIOD_INVALID", spec
            assert body["error"]["message"]
            assert body["error"]["details"] is None


def test_charts_month_overflow_period_maps_to_period_invalid(users):
    # "9999-12" overflows date.max in month_period's end-of-month arithmetic
    # (domain/periods.py:62) — must surface as the 422 PERIOD_INVALID
    # envelope, never a 500 INTERNAL_ERROR (R1).
    with _client(users[0]) as client:
        response = client.get(_CHARTS, params={"period": "9999-12"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "PERIOD_INVALID"
    assert body["error"]["message"]
    assert body["error"]["details"] is None


def test_charts_empty_user_is_zeroed_constants_and_empty_arrays(users):
    with _client(users[0]) as client:
        body = client.get(_CHARTS, params={"period": "2099-01"}).json()

    assert body["savings_target_pct"] == float(SAVINGS_TARGET_PCT)
    assert body["savings_goal_pct"] == float(SAVINGS_GOAL_PCT)
    assert body["sparklines"] == {"income": [], "expenses": []}
    assert body["category_totals"] == []
    assert body["budget_vs_actual"] == []
    # Legacy trend always renders every calendar month intersecting the
    # period (dashboard.py:1036-1051), so an empty month is a zeroed bucket.
    assert body["monthly_trend"] == [{"month": "2099-01", "income_eur": 0.0,
                                      "expenses_eur": 0.0, "savings_eur": 0.0}]
    assert body["savings_balance"] == []
    assert body["allocation"] == []
    assert body["top_expenses"] == []


def test_charts_category_totals_and_budget_statuses(users):
    user_id = users[0]
    # Exactly at the legacy threshold (dashboard.py:1011 uses >=) -> "near".
    at_threshold = 100.0 * NEAR_LIMIT_THRESHOLD
    assert at_threshold / 100.0 == NEAR_LIMIT_THRESHOLD
    for category, rows in (("Food", [(date(2026, 3, 5), 100.0), (date(2026, 3, 20), 50.0)]),
                           ("Transport", [(date(2026, 3, 10), 90.0)]),
                           ("Utilities", [(date(2026, 3, 18), at_threshold)]),
                           ("Fun", [(date(2026, 3, 15), 50.0)]),
                           ("Gifts", [(date(2026, 3, 12), 25.0)])):
        for row_date, amount in rows:
            _expense(user_id, row_date, category, amount)
    _expense(user_id, date(2026, 4, 2), "Food", 999.0)  # outside the period
    for category, budget in (("Food", 100.0), ("Transport", 100.0),
                             ("Utilities", 100.0), ("Fun", 100.0)):
        db.add_budget(user_id, {"year": 2026, "month": 3, "category": category,
                                "subcategory": "", "budgeted_eur": budget})

    with _client(user_id) as client:
        body = client.get(_CHARTS, params={"period": "2026-03"}).json()

    assert body["category_totals"] == [
        {"category": "Food", "amount_eur": 150.0},
        {"category": "Transport", "amount_eur": 90.0},
        {"category": "Utilities", "amount_eur": round(at_threshold, 2)},
        {"category": "Fun", "amount_eur": 50.0},
        {"category": "Gifts", "amount_eur": 25.0},
    ]
    statuses = {row["category"]: row for row in body["budget_vs_actual"]}
    assert statuses["Food"]["status"] == "over"          # 150 > 100
    assert statuses["Transport"]["status"] == "near"     # 0.9 > NEAR_LIMIT_THRESHOLD
    assert 1.0 > 0.9 and 0.9 > NEAR_LIMIT_THRESHOLD
    assert statuses["Utilities"] == {"category": "Utilities", "budget_eur": 100.0,
                                     "actual_eur": round(at_threshold, 2),
                                     "status": "near",   # ratio == threshold
                                     "budget_months": 1}
    assert statuses["Fun"] == {"category": "Fun", "budget_eur": 100.0,
                               "actual_eur": 50.0, "status": "on_track",
                               "budget_months": 1}
    # Zero-budget category included only because it has spend (legacy renders
    # budget-less categories via the outer merge, dashboard.py:1002-1008).
    assert statuses["Gifts"] == {"category": "Gifts", "budget_eur": 0.0,
                                 "actual_eur": 25.0, "status": "on_track",
                                 "budget_months": 0}
    assert set(statuses) == {"Food", "Transport", "Utilities", "Fun", "Gifts"}


def test_a_year_compares_budgets_with_the_spending_of_the_same_months(users):
    # NJO-124: spending in months without a budget made a year look over budget.
    user_id = users[0]
    for month in range(5, 12):
        _expense(user_id, date(2025, month, 10), "Groceries", 240.0)
    _expense(user_id, date(2025, 12, 10), "Groceries", 200.0)
    _expense(user_id, date(2025, 11, 5), "Fun", 50.0)
    _expense(user_id, date(2025, 12, 5), "Fun", 90.0)
    _expense(user_id, date(2025, 6, 5), "Gifts", 25.0)
    for month, category, amount in ((12, "Groceries", 250.0), (11, "Fun", 60.0), (12, "Fun", 60.0)):
        db.add_budget(user_id, {"year": 2025, "month": month, "category": category,
                                "subcategory": "", "budgeted_eur": amount})

    with _client(user_id) as client:
        rows = client.get(_CHARTS, params={"period": "2025"}).json()["budget_vs_actual"]
        home = client.get("/api/web/v1/home", params={"period": "2025"}).json()

    assert rows == [
        {"category": "Fun", "budget_eur": 120.0, "actual_eur": 140.0,
         "status": "over", "budget_months": 2},
        {"category": "Gifts", "budget_eur": 0.0, "actual_eur": 25.0,
         "status": "on_track", "budget_months": 0},
        {"category": "Groceries", "budget_eur": 250.0, "actual_eur": 200.0,
         "status": "on_track", "budget_months": 1},
    ]
    assert home["attention_items"] == [
        {"category": "Fun", "message": "Budget exceeded", "amount_eur": 20.0},
    ]
    progress = next(kpi["value"] for kpi in home["kpis"] if kpi["key"] == "plan_progress")
    assert progress == round(340 / 370, 4)


def test_charts_monthly_trend_whole_calendar_months_on_quarter(users):
    user_id = users[0]
    _expense(user_id, date(2026, 3, 31), "Food", 70.0)   # before Q2 — excluded
    _expense(user_id, date(2026, 4, 1), "Food", 10.0)
    _expense(user_id, date(2026, 5, 15), "Food", 20.0)
    _expense(user_id, date(2026, 6, 30), "Food", 30.0)
    _expense(user_id, date(2026, 7, 1), "Food", 40.0)    # after Q2 — excluded
    _income(user_id, date(2026, 4, 10), 1000.0)
    _income(user_id, date(2026, 6, 1), 500.0)
    _deposit(user_id, date(2026, 5, 1), "Vacation", 100.0)

    with _client(user_id) as client:
        body = client.get(_CHARTS, params={"period": "2026-Q2"}).json()

    assert body["monthly_trend"] == [
        {"month": "2026-04", "income_eur": 1000.0, "expenses_eur": 10.0, "savings_eur": 0.0},
        {"month": "2026-05", "income_eur": 0.0, "expenses_eur": 20.0, "savings_eur": 100.0},
        {"month": "2026-06", "income_eur": 500.0, "expenses_eur": 30.0, "savings_eur": 0.0},
    ]


def test_charts_savings_balance_series_grouped_by_goal(users):
    user_id = users[0]
    _deposit(user_id, date(2026, 2, 1), "Emergency", 500.0)   # before period
    _deposit(user_id, date(2026, 3, 1), "Emergency", 100.0)
    _deposit(user_id, date(2026, 3, 15), "Emergency", 50.0)
    _deposit(user_id, date(2026, 3, 10), "Vacation", 200.0)
    _deposit(user_id, date(2026, 4, 1), "Vacation", 999.0)    # after period

    with _client(user_id) as client:
        body = client.get(_CHARTS, params={"period": "2026-03"}).json()

    assert body["savings_balance"] == [
        {"goal": "Emergency", "series": [
            {"date": "2026-03-01", "balance_eur": 600.0},
            {"date": "2026-03-15", "balance_eur": 650.0},
        ]},
        {"goal": "Vacation", "series": [{"date": "2026-03-10", "balance_eur": 200.0}]},
    ]


def test_charts_allocation_slices_use_all_time_semantics(users):
    user_id = users[0]
    _deposit(user_id, date(2026, 1, 5), "Vacation", 200.0)
    _deposit(user_id, date(2026, 2, 5), "Vacation", 100.0)

    with _client(user_id) as client:
        body = client.get(_CHARTS, params={"period": "2026-03"}).json()

    assert body["allocation"] == [{"label": "🎯 Vacation", "amount_eur": 300.0}]


def test_charts_top_expenses_capped_at_ten_sorted_desc(users):
    user_id = users[0]
    for index in range(12):
        _expense(user_id, date(2026, 3, index + 1), "Food", float(index + 1),
                 description=f"row-{index}")

    with _client(user_id) as client:
        body = client.get(_CHARTS, params={"period": "2026-03"}).json()

    top = body["top_expenses"]
    assert len(top) == 10
    amounts = [row["amount_eur"] for row in top]
    assert amounts == sorted(amounts, reverse=True)
    assert amounts[0] == 12.0
    assert top[0] == {"date": "2026-03-12", "description": "row-11", "category": "Food",
                      "amount": 12.0, "currency": "EUR", "amount_eur": 12.0}


def test_charts_sparklines_last_seven_days_clipped_to_period_start(users):
    user_id = users[0]
    _expense(user_id, date(2026, 3, 30), "Food", 10.0)
    _expense(user_id, date(2026, 3, 31), "Food", 5.0)
    _expense(user_id, date(2026, 3, 20), "Food", 77.0)   # outside the 7-day grid
    _income(user_id, date(2026, 3, 28), 100.0)

    _expense(user_id, date.today(), "Food", 3.0)         # exercises "current" grid

    with _client(user_id) as client:
        body = client.get(_CHARTS, params={"period": "2026-03"}).json()
        current = client.get(_CHARTS).json()

    # Full-month period: grid is Mar 25..31 (dashboard.py:677-693).
    assert len(body["sparklines"]["income"]) <= 7
    assert body["sparklines"]["expenses"] == [0.0, 0.0, 0.0, 0.0, 0.0, 10.0, 5.0]
    assert body["sparklines"]["income"] == [0.0, 0.0, 0.0, 100.0, 0.0, 0.0, 0.0]
    # "current" grid is clipped to the period start (min(7, day of month)).
    today = date.today()
    assert len(current["sparklines"]["expenses"]) == min(7, today.day)
    assert current["sparklines"]["expenses"][-1] == 3.0


def test_charts_round_amounts_to_two_decimals(users):
    user_id = users[0]
    _expense(user_id, date(2026, 3, 30), "Food", 10.12345)  # inside the 7-day grid

    with _client(user_id) as client:
        body = client.get(_CHARTS, params={"period": "2026-03"}).json()

    assert body["category_totals"] == [{"category": "Food", "amount_eur": 10.12}]
    assert body["monthly_trend"][0]["expenses_eur"] == 10.12
    assert body["top_expenses"][0]["amount_eur"] == 10.12
    assert body["sparklines"]["expenses"][-2] == 10.12


def test_charts_are_scoped_to_the_requesting_user(users):
    first, second = users
    _expense(first, date(2026, 3, 5), "Food", 42.0)
    _deposit(first, date(2026, 3, 6), "Emergency", 500.0)
    _deposit(second, date(2026, 3, 6), "Vacation", 10.0)

    with _client(first) as client:
        mine = client.get(_CHARTS, params={"period": "2026-03"}).json()
    with _client(second) as client:
        theirs = client.get(_CHARTS, params={"period": "2026-03"}).json()

    assert mine["category_totals"] == [{"category": "Food", "amount_eur": 42.0}]
    assert len(mine["top_expenses"]) == 1
    assert mine["allocation"] == [{"label": "🎯 Emergency", "amount_eur": 500.0}]
    assert theirs["category_totals"] == []
    assert theirs["top_expenses"] == []
    assert theirs["allocation"] == [{"label": "🎯 Vacation", "amount_eur": 10.0}]


def test_charts_response_model_forbids_unknown_fields(users):
    with _client(users[0]) as client:
        response = client.get(_CHARTS, params={"period": "2026-03"})

    assert response.status_code == 200
    body = response.json()
    HomeChartsResponse(**body)  # round-trips cleanly

    top_level = dict(body)
    top_level["mystery"] = 1
    with pytest.raises(ValidationError):
        HomeChartsResponse(**top_level)

    nested = dict(body)
    nested["sparklines"] = dict(body["sparklines"], nope=1)
    with pytest.raises(ValidationError):
        HomeChartsResponse(**nested)
