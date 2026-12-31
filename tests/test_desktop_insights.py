"""GET /api/web/v1/insights — deterministic, user-scoped desktop Insights.

Bare-app FastAPI tests mirroring tests/test_desktop_home_activity.py: the
insights route module is registered on a stub app with a stub principal and
the same envelope wiring as server/desktop.app.create_app, so the error codes
asserted here are the ones the real desktop app emits.

The route is a thin orchestrator over services.finance_queries (month_over_
month / get_category_breakdown / unusual_expenses / forecast / anomalies,
which delegate to forecasting.py). These tests pin the EXISTING behavior:

- period grammar is the MONTH grammar only (current|last|YYYY-MM aliases),
  not the wider home/charts quarter/year grammar;
- trend parity with finance_queries.month_over_month (incl. rounding and
  direction edge rules);
- top categories sorted desc and capped by the shared `limit` param;
- unusual expenses = per-category mean x2 multiplier over ALL history
  (the period param does not filter them), db date-desc order;
- forecast fallback flag + history_months = calendar months SPANNED;
- anomalies require >= 20 rows (forecasting.MIN_ROWS_FOR_ANOMALIES), are
  capped by `limit`, severity in {high, medium, low}, <= 5 string reasons;
- user isolation, 422 envelopes for bad period/limit params, 401 control.
"""

from datetime import date, datetime, timedelta, timezone
import math
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

import db
from auth import hash_password
from domain.errors import http_error, unexpected_error, validation_error
from server.desktop.insights import InsightsResponse, register_insights_routes
from services import finance_queries as finance

_ROOT = Path(__file__).resolve().parents[1]
_INSIGHTS = "/api/web/v1/insights"
_SEVERITIES = {"high", "medium", "low"}
_MODELS = {"last_month", "mean_3", "mean_6", "ewma", "ets", "hybrid"}


@pytest.fixture()
def users():
    db.init_db()
    ids = [
        db.create_user(f"insights_api_{i}", f"insights_api_{i}@example.test",
                       hash_password("test1234"), f"Insights API {i}")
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
    register_insights_routes(app, lambda: {"user_id": user_id},
                             lambda: {"user_id": user_id})
    return TestClient(app)


def _expense(uid, d, category, amount, description="x"):
    db.add_expense(uid, {"date": d, "category": category,
                         "description": description, "amount": amount,
                         "currency": "EUR", "amount_eur": amount})


def test_daily_spending_is_scoped_and_excludes_future_dates(users, monkeypatch):
    class Today(date):
        @classmethod
        def today(cls):
            return cls(2024, 3, 3)

    monkeypatch.setattr("server.desktop.insights.Date", Today)
    mine, other = users
    _expense(mine, date(2024, 1, 31), "Food", 300)
    _expense(mine, date(2024, 2, 29), "Food", 7)
    _expense(mine, date(2024, 3, 1), "Food", 10.12)
    _expense(mine, date(2024, 3, 1), "Travel", 2.34)
    _expense(mine, date(2024, 3, 4), "Food", 200)
    _expense(other, date(2024, 3, 2), "Food", 500)
    with _client(mine) as client:
        response = client.get(_INSIGHTS + "/daily")
    assert response.status_code == 200
    assert response.json() == {
        "through": "2024-03-03", "previous_start": "2024-02-01",
        "previous_eur": [0.0] * 28 + [7.0], "current_eur": [12.46, 0.0, 0.0],
    }


def test_daily_spending_crosses_year_and_never_truncates_to_the_activity_limit(monkeypatch):
    import pandas as pd

    rows = pd.DataFrame({
        "date": pd.to_datetime(["2025-12-31"] * 101 + ["2026-01-01"]),
        "amount_eur": [1.0] * 101 + [-2.0],
    })
    monkeypatch.setattr(db, "get_expenses", lambda uid: rows)
    data = finance.daily_spending(123, date(2026, 1, 1))
    assert data["previous_eur"] == [0.0] * 30 + [101.0]
    assert data["current_eur"] == [-2.0]
    monkeypatch.setattr(db, "get_expenses", lambda uid: pd.DataFrame())
    empty = finance.daily_spending(123, date(2026, 1, 1))
    assert empty["previous_eur"] == [0.0] * 31
    assert empty["current_eur"] == [0.0]


def _seed_six_month_history(uid):
    """2025-09..2026-02, every month non-empty and gap-free (ETS-eligible),
    31 rows total so anomaly scanning (>= 20 rows) is active too."""
    months = [(2025, 9), (2025, 10), (2025, 11), (2025, 12),
              (2026, 1), (2026, 2)]
    totals = [300.0, 310.0, 290.0, 330.0, 320.0, 340.0]
    for (year, month), total in zip(months, totals):
        _expense(uid, date(year, month, 1), "Food", round(total * 0.6, 2),
                 f"food {year}-{month}")
        _expense(uid, date(year, month, 12), "Travel", round(total * 0.4, 2),
                 f"travel {year}-{month}")
    index = 0
    for year, month in months:
        for day in (3, 6, 9):
            _expense(uid, date(year, month, day), "Coffee",
                     4.0 + (index % 3), f"coffee {index}")
            index += 1
    _expense(uid, date(2026, 2, 20), "Coffee", 250.0, "gold-plated coffee")
    # 2026-02 total: 204 + 136 + (4+5+6) + 250 = 605; 2026-01 total: 335.


# ── Clean typed state & response shape ───────────────────────────────────────

def test_insights_empty_user_is_a_clean_typed_state(users):
    with _client(users[0]) as client:
        response = client.get(_INSIGHTS, params={"period": "2099-01"})

    assert response.status_code == 200
    assert response.json() == {
        "period": {"start": "2099-01-01", "end_exclusive": "2099-02-01"},
        "trend": {"current_eur": 0.0, "previous_eur": 0.0,
                  "change_pct": 0.0, "direction": "same"},
        "top_categories": [],
        "unusual_expenses": [],
        "forecast": {"total_eur": None, "lower_eur": None, "upper_eur": None,
                     "fallback": True, "history_months": 0,
                     "selected_model": "last_month",
                     "selection_reason": "baseline (no history)",
                     "backtest_origins": 0, "metrics": [], "by_category": []},
        "anomalies": [],
        # Wave-8D additive sections degrade to their empty shapes (the
        # legacy forecast page's "Log expenses to see a forecast" state and
        # the empty subscription watch).
        "forecast_depth": None,
        "subscriptions": [],
    }


def test_insights_section_field_sets_are_exact(users):
    with _client(users[0]) as client:
        body = client.get(_INSIGHTS, params={"period": "2099-01"}).json()

    assert set(body) == {"period", "trend", "top_categories",
                         "unusual_expenses", "forecast", "anomalies",
                         "forecast_depth", "subscriptions"}
    assert set(body["period"]) == {"start", "end_exclusive"}
    assert set(body["trend"]) == {"current_eur", "previous_eur",
                                  "change_pct", "direction"}
    assert set(body["forecast"]) == {"total_eur", "lower_eur", "upper_eur",
                                     "fallback", "history_months",
                                     "selected_model", "selection_reason",
                                     "backtest_origins", "metrics",
                                     "by_category"}


# ── Period grammar (month-only, unlike /home/charts) ─────────────────────────

def test_insights_period_grammar_month_matrix(users):
    today = date.today()

    def next_month(d):
        return (d.replace(day=28) + timedelta(days=4)).replace(day=1)

    last_first = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    cases = {
        "current": (today.replace(day=1), next_month(today)),
        "this": (today.replace(day=1), next_month(today)),
        "now": (today.replace(day=1), next_month(today)),
        "last": (last_first, next_month(last_first)),
        "previous": (last_first, next_month(last_first)),
        "2026-03": (date(2026, 3, 1), date(2026, 4, 1)),
        # month_period strips + lowercases before matching
        "  CURRENT  ": (today.replace(day=1), next_month(today)),
    }
    with _client(users[0]) as client:
        default = client.get(_INSIGHTS).json()
        assert default["period"] == {
            "start": today.replace(day=1).isoformat(),
            "end_exclusive": next_month(today).isoformat(),
        }
        for spec, (start, end) in cases.items():
            body = client.get(_INSIGHTS, params={"period": spec}).json()
            assert body["period"] == {"start": start.isoformat(),
                                      "end_exclusive": end.isoformat()}, spec


def test_insights_rejects_non_month_grammar_with_period_invalid(users):
    # Quarters/years are /home/charts grammar (parse_chart_period); the
    # insights slice only accepts the month grammar via finance.month_bounds.
    with _client(users[0]) as client:
        # ("2026-3" is NOT here: strptime's %Y-%m tolerates unpadded months)
        for spec in ("bogus", "2026", "2026-Q2", "13-99", "26", "2026--3"):
            response = client.get(_INSIGHTS, params={"period": spec})
            assert response.status_code == 422, spec
            body = response.json()
            assert body["error"]["code"] == "PERIOD_INVALID", spec
            assert body["error"]["message"], spec
            assert body["error"]["details"] is None, spec


def test_insights_limit_validation_uses_project_envelope(users):
    with _client(users[0]) as client:
        for bad in (0, -1, 11, 501):
            response = client.get(_INSIGHTS, params={"limit": bad})
            assert response.status_code == 422, bad
            body = response.json()
            assert body["error"]["code"] == "VALIDATION_ERROR"
            assert body["error"]["details"][0]["loc"] == ["query", "limit"]
        for boundary in (1, 5, 10):
            assert client.get(_INSIGHTS,
                              params={"limit": boundary}).status_code == 200


def test_insights_period_length_is_bounded(users):
    with _client(users[0]) as client:
        response = client.get(_INSIGHTS, params={"period": "x" * 21})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"][0]["loc"] == ["query", "period"]


# ── Trend: parity with finance_queries.month_over_month ──────────────────────

def test_insights_trend_parity_with_finance_queries(users):
    user_id = users[0]
    _seed_six_month_history(user_id)
    frame = db.get_expenses(user_id)

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-02"}).json()

    expected = finance.month_over_month(frame, "amount_eur", 2026, 2)
    assert body["trend"] == {"current_eur": expected["current"],
                             "previous_eur": expected["previous"],
                             "change_pct": expected["change_pct"],
                             "direction": expected["trend"]}
    assert body["trend"] == {"current_eur": 605.0, "previous_eur": 335.0,
                             "change_pct": 80.6, "direction": "up"}


def test_insights_trend_rounds_change_pct_to_one_decimal(users):
    user_id = users[0]
    # 100 vs 300 -> -66.666...% must arrive already rounded to 1 decimal.
    _expense(user_id, date(2026, 1, 5), "Food", 300.0)
    _expense(user_id, date(2026, 2, 5), "Food", 100.0)

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-02"}).json()

    assert body["trend"]["change_pct"] == -66.7
    assert body["trend"]["direction"] == "down"


def test_insights_trend_direction_and_change_pct_edge_matrix(users):
    user_id = users[0]
    for day, amount in ((date(2025, 11, 5), 100.0),   # earliest month of data
                        (date(2025, 12, 5), 200.0),
                        (date(2026, 1, 5), 200.0),
                        (date(2026, 2, 5), 50.0)):
        _expense(user_id, day, "Food", amount)

    with _client(user_id) as client:
        up = client.get(_INSIGHTS, params={"period": "2025-12"}).json()
        same = client.get(_INSIGHTS, params={"period": "2026-01"}).json()
        down = client.get(_INSIGHTS, params={"period": "2026-02"}).json()
        prev_zero = client.get(_INSIGHTS,
                               params={"period": "2025-11"}).json()

    assert up["trend"] == {"current_eur": 200.0, "previous_eur": 100.0,
                           "change_pct": 100.0, "direction": "up"}
    assert same["trend"] == {"current_eur": 200.0, "previous_eur": 200.0,
                             "change_pct": 0.0, "direction": "same"}
    assert down["trend"] == {"current_eur": 50.0, "previous_eur": 200.0,
                             "change_pct": -75.0, "direction": "down"}
    # previous month has no data and current > 0 -> +100% "up", never div/0
    assert prev_zero["trend"] == {"current_eur": 100.0, "previous_eur": 0.0,
                                  "change_pct": 100.0, "direction": "up"}


# ── Top categories ────────────────────────────────────────────────────────────

def test_insights_top_categories_ordered_desc_and_capped_by_limit(users):
    user_id = users[0]
    for index in range(6):
        _expense(user_id, date(2026, 3, index + 1), f"Cat{index}",
                 float(index + 1) * 10)
    _expense(user_id, date(2026, 4, 2), "Food", 999.0)  # outside the month

    with _client(user_id) as client:
        limited = client.get(_INSIGHTS,
                             params={"period": "2026-03", "limit": 3}).json()
        default = client.get(_INSIGHTS, params={"period": "2026-03"}).json()

    # sorted by amount desc (finance.get_category_breakdown + route sort),
    # capped at the shared limit param; default limit is 5
    assert limited["top_categories"] == [
        {"category": "Cat5", "amount_eur": 60.0},
        {"category": "Cat4", "amount_eur": 50.0},
        {"category": "Cat3", "amount_eur": 40.0},
    ]
    assert [item["category"] for item in default["top_categories"]] == \
        ["Cat5", "Cat4", "Cat3", "Cat2", "Cat1"]
    assert all(item["category"] != "Food"
               for item in default["top_categories"])
    assert set(default["top_categories"][0]) == {"category", "amount_eur"}


def test_insights_top_categories_sum_same_category_in_month(users):
    user_id = users[0]
    _expense(user_id, date(2026, 3, 2), "Food", 50.0)
    _expense(user_id, date(2026, 3, 20), "Food", 30.0)
    _expense(user_id, date(2026, 3, 15), "Travel", 70.0)

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-03"}).json()

    assert body["top_categories"] == [
        {"category": "Food", "amount_eur": 80.0},
        {"category": "Travel", "amount_eur": 70.0},
    ]


# ── Unusual expenses (per-category mean x2, all-history) ─────────────────────

def test_insights_unusual_expense_selection_logic(users):
    user_id = users[0]
    # Food: 100 + 50 + 30 + 200 -> mean 95; only 200 > 2*95 is flagged.
    _expense(user_id, date(2026, 2, 10), "Food", 100.0)
    _expense(user_id, date(2026, 3, 2), "Food", 50.0)
    _expense(user_id, date(2026, 3, 8), "Food", 30.0)
    _expense(user_id, date(2026, 3, 25), "Food", 200.0, "big feast")
    # Coffee: 4+5+6+30 -> mean 11.25; only 30 > 22.5 is flagged.
    _expense(user_id, date(2026, 3, 5), "Coffee", 4.0)
    _expense(user_id, date(2026, 3, 6), "Coffee", 5.0)
    _expense(user_id, date(2026, 3, 7), "Coffee", 6.0)
    _expense(user_id, date(2026, 3, 27), "Coffee", 30.0, "mega coffee")

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-03"}).json()

    unusual = body["unusual_expenses"]
    assert [row["description"] for row in unusual] == \
        ["mega coffee", "big feast"]          # date-desc (db) order
    assert set(unusual[0]) == {"id", "date", "description", "category",
                               "amount_eur"}
    assert unusual[0]["category"] == "Coffee"
    assert unusual[0]["amount_eur"] == 30.0
    assert unusual[0]["date"] == "2026-03-27"
    assert unusual[0]["id"]                       # expense id survives


def test_insights_unusual_expenses_recency_order_and_limit_cap(users):
    user_id = users[0]
    for index in range(6):
        _expense(user_id, date(2026, 3, index + 1), "Groceries", 5.0,
                 f"small {index}")
    for index in range(3):
        # Groceries mean = (6*5 + 3*50)/9 = 20; each 50 > 2*20 -> all three
        # spikes are unusual, the small rows are not.
        _expense(user_id, date(2026, 3, 10 + index), "Groceries", 50.0,
                 f"spike {index}")

    with _client(user_id) as client:
        full = client.get(_INSIGHTS, params={"period": "2026-03"}).json()
        limited = client.get(_INSIGHTS, params={"period": "2026-03",
                                                "limit": 2}).json()

    descriptions = [row["description"] for row in full["unusual_expenses"]]
    assert descriptions == ["spike 2", "spike 1", "spike 0"]
    # head(limit) keeps the MOST RECENT unusual rows, not the largest
    assert [row["description"] for row in limited["unusual_expenses"]] == \
        ["spike 2", "spike 1"]


def test_insights_unusual_expenses_ignore_the_period_parameter(users):
    user_id = users[0]
    _expense(user_id, date(2026, 1, 5), "Books", 10.0)
    _expense(user_id, date(2026, 1, 6), "Books", 10.0)
    _expense(user_id, date(2026, 1, 20), "Books", 60.0, "rare tome")
    # March has NO data at all.

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-03"}).json()

    # The unusual scan runs over ALL history (db.get_expenses), so the
    # January outlier is reported even for an empty selected month, while
    # the period-scoped sections stay zeroed.
    assert [row["description"] for row in body["unusual_expenses"]] == \
        ["rare tome"]
    assert body["trend"]["current_eur"] == 0.0
    assert body["top_categories"] == []


# ── Forecast (fallback flag + history_months semantics + parity) ─────────────

def test_insights_forecast_fallback_and_history_months_span_semantics(users):
    user_id = users[0]
    # Two rows spanning Jan..Mar 2025 -> 3 calendar months, not 2 rows.
    _expense(user_id, date(2025, 1, 5), "Food", 100.0)
    _expense(user_id, date(2025, 3, 5), "Food", 120.0)

    with _client(user_id) as client:
        sparse = client.get(_INSIGHTS, params={"period": "2025-03"}).json()

    forecast = sparse["forecast"]
    assert forecast["fallback"] is True          # gaps -> no ETS series
    assert forecast["total_eur"] is None
    assert forecast["lower_eur"] is None
    assert forecast["upper_eur"] is None
    assert forecast["history_months"] == 3       # span, not row count

    contiguous = users[1]
    _expense(contiguous, date(2026, 1, 5), "Food", 100.0)
    _expense(contiguous, date(2026, 2, 5), "Food", 120.0)
    with _client(contiguous) as client:
        short = client.get(_INSIGHTS, params={"period": "2026-02"}).json()

    # Contiguous but < 6 months (MIN_HISTORY_MONTHS) -> still fallback; fewer
    # than 3 backtest origins always retain the baseline model.
    assert short["forecast"]["fallback"] is True
    assert short["forecast"]["history_months"] == 2
    assert short["forecast"]["selected_model"] == "last_month"
    assert short["forecast"]["selection_reason"] == \
        "baseline (fewer than 3 backtest origins)"


def test_insights_forecast_parity_with_finance_queries(users):
    user_id = users[0]
    _seed_six_month_history(user_id)

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-02"}).json()

    raw = finance.forecast(user_id)
    assert body["forecast"] == {
        "total_eur": raw["total"], "lower_eur": raw["lower"],
        "upper_eur": raw["upper"], "fallback": raw["fallback"],
        "history_months": raw["history_months"],
        "selected_model": raw["selected_model"],
        "selection_reason": raw["selection_reason"],
        "backtest_origins": 3,
        "metrics": [{"model": name, "mae_eur": item["mae"],
                     "smape_pct": item["smape"], "bias_eur": item["bias"]}
                    for name, item in raw["model_metrics"].items()],
        "by_category": [
            {"category": name, "amount_eur": raw["by_category"][name]}
            for name in sorted(raw["by_category"],
                               key=raw["by_category"].get, reverse=True)],
    }


def test_insights_forecast_six_month_history_upgrades_from_fallback(users):
    user_id = users[0]
    _seed_six_month_history(user_id)

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-02"}).json()

    forecast = body["forecast"]
    assert forecast["fallback"] is False
    assert forecast["history_months"] >= 6
    assert forecast["selected_model"] in _MODELS
    for key in ("total_eur", "lower_eur", "upper_eur"):
        assert isinstance(forecast[key], float)
        assert math.isfinite(forecast[key])
    assert forecast["lower_eur"] <= forecast["total_eur"] <= \
        forecast["upper_eur"]


def test_insights_forecast_defensive_coercions(users, monkeypatch):
    # _forecast() must sanitize a degenerate orchestrator dict instead of
    # leaking NaN/None-model values onto the wire.
    monkeypatch.setattr(finance, "forecast", lambda uid: {
        "total": float("nan"), "lower": None, "upper": None,
        "fallback": None, "history_months": -5,
        "selected_model": None, "selection_reason": None,
    })
    with _client(users[0]) as client:
        response = client.get(_INSIGHTS, params={"period": "2026-03"})

    assert response.status_code == 200
    assert response.json()["forecast"] == {
        "total_eur": 0.0,            # non-finite number -> default 0.0
        "lower_eur": None, "upper_eur": None,
        "fallback": False,           # bool(None) -> False
        "history_months": 0,         # negative clamped to 0 (Field ge=0)
        "selected_model": "baseline",
        "selection_reason": "",
        "backtest_origins": 0, "metrics": [], "by_category": [],
    }


# ── Anomalies (IsolationForest scan caps & bounds) ───────────────────────────

def test_insights_anomalies_need_minimum_history(users):
    user_id = users[0]
    for index in range(5):    # < forecasting.MIN_ROWS_FOR_ANOMALIES (20)
        _expense(user_id, date(2026, 3, index + 1), "Food", 10.0 + index)

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-03"}).json()

    assert body["anomalies"] == []


def test_insights_anomalies_cap_severity_and_score_bounds(users):
    user_id = users[0]
    _seed_six_month_history(user_id)    # 31 rows, includes a 250 EUR outlier

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-02"}).json()
        capped = client.get(_INSIGHTS, params={"period": "2026-02",
                                               "limit": 1}).json()

    anomalies = body["anomalies"]
    assert 1 <= len(anomalies) <= 5                     # default limit 5
    assert len(capped["anomalies"]) == 1                # limit param caps
    descriptions = {row["description"] for row in anomalies}
    assert "gold-plated coffee" in descriptions         # the outlier is caught
    for row in anomalies:
        assert set(row) == {"date", "description", "category", "amount_eur",
                            "anomaly_score", "severity", "reasons"}
        date.fromisoformat(row["date"])                 # ISO date on the wire
        assert row["severity"] in _SEVERITIES
        assert isinstance(row["anomaly_score"], float)
        assert math.isfinite(row["anomaly_score"])
        assert isinstance(row["reasons"], list)
        assert len(row["reasons"]) <= 5
        assert all(isinstance(reason, str) and reason
                   for reason in row["reasons"])
    outlier = next(row for row in anomalies
                   if row["description"] == "gold-plated coffee")
    assert outlier["amount_eur"] == 250.0
    assert outlier["category"] == "Coffee"


def test_insights_anomalies_degrade_to_empty_on_backend_error(users,
                                                               monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("model backend exploded")

    monkeypatch.setattr(finance, "anomalies", explode)
    with _client(users[0]) as client:
        response = client.get(_INSIGHTS, params={"period": "2026-03"})

    assert response.status_code == 200
    assert response.json()["anomalies"] == []


# ── Isolation, determinism, auth, response model ─────────────────────────────

def test_insights_are_scoped_to_the_requesting_user(users):
    first, second = users
    _expense(first, date(2026, 3, 5), "Food", 42.0, "private")
    for index in range(3):
        _expense(first, date(2026, 3, 6 + index), "Books", 10.0)
    # Books mean 22.5; 60 > 2*22.5 -> the only unusual row for this user.
    _expense(first, date(2026, 3, 9), "Books", 60.0, "solo spike")
    _expense(second, date(2026, 3, 6), "Food", 999.0, "other")

    with _client(first) as client:
        mine = client.get(_INSIGHTS, params={"period": "2026-03"}).json()
    with _client(second) as client:
        theirs = client.get(_INSIGHTS, params={"period": "2026-03"}).json()

    assert mine["trend"]["current_eur"] == 132.0
    assert mine["top_categories"] == [{"category": "Books",
                                       "amount_eur": 90.0},
                                      {"category": "Food",
                                       "amount_eur": 42.0}]
    assert [row["description"] for row in mine["unusual_expenses"]] == \
        ["solo spike"]
    assert all(row["description"] != "other"
               for row in mine["unusual_expenses"])
    assert theirs["trend"]["current_eur"] == 999.0
    assert theirs["top_categories"] == [{"category": "Food",
                                         "amount_eur": 999.0}]
    assert theirs["unusual_expenses"] == []


def test_insights_are_deterministic_across_calls(users):
    user_id = users[0]
    _seed_six_month_history(user_id)

    with _client(user_id) as client:
        first = client.get(_INSIGHTS, params={"period": "2026-02"}).json()
        second = client.get(_INSIGHTS, params={"period": "2026-02"}).json()

    assert first == second


def test_insights_requires_authentication():
    # Mirrors tests/test_desktop_api.py auth controls: the REAL desktop app
    # must answer an anonymous /insights with the exact 401 envelope.
    from server.desktop.app import app

    with TestClient(app) as client:
        response = client.get(_INSIGHTS)

    assert response.status_code == 401
    assert response.json() == {"error": {"code": "UNAUTHENTICATED",
                                         "message": "Authentication required",
                                         "details": None}}


def test_insights_response_model_forbids_unknown_fields(users):
    with _client(users[0]) as client:
        response = client.get(_INSIGHTS, params={"period": "2026-03"})

    assert response.status_code == 200
    body = response.json()
    InsightsResponse(**body)      # round-trips cleanly

    top_level = dict(body)
    top_level["mystery"] = 1
    with pytest.raises(ValidationError):
        InsightsResponse(**top_level)

    nested = dict(body)
    nested["trend"] = dict(body["trend"], nope=1)
    with pytest.raises(ValidationError):
        InsightsResponse(**nested)

    nested_forecast = dict(body)
    nested_forecast["forecast"] = dict(body["forecast"], nope=1)
    with pytest.raises(ValidationError):
        InsightsResponse(**nested_forecast)

    # Wave-8D sections carry the same closed-model guarantee.
    empty = InsightsResponse(**body)
    assert empty.forecast_depth is None and empty.subscriptions == []
    with_depth = dict(body, forecast_depth=dict(body["forecast_depth"] or {}, nope=1))
    with_depth["forecast_depth"] = {
        "cycle_start": "2026-03-10", "cycle_end": "2026-04-09",
        "cycle_anchored": True, "days_in_period": 31, "days_elapsed": 11,
        "days_remaining": 20, "spent_so_far_eur": 0.0, "daily_avg_eur": 0.0,
        "projected_total_eur": 0.0, "lower_eur": 0.0, "upper_eur": 0.0,
        "band_basis": "naive_15pct", "method": "average", "salary_eur": 0.0,
        "fixed_eur": 0.0,
        "discretionary_eur": 0.0, "under_fixed": False,
        "budget_total_eur": 0.0, "on_track": True, "over_under_eur": 0.0,
        "target_per_day_eur": 0.0, "nope": 1,
    }
    with pytest.raises(ValidationError):
        InsightsResponse(**with_depth)
    with_subs = dict(body, subscriptions=[{"description": "x", "nope": 1}])
    with pytest.raises(ValidationError):
        InsightsResponse(**with_subs)


# ── Forecast depth (Wave-8D: salary-cycle projection, legacy parity) ─────────
#
# Mirrors app_pages/forecast.py's DEFAULT "Period average" method: the cycle
# is anchored on the latest salary income entry (forecast.py:41-58, fallback
# = the 10th via compute_salary_cycle, domain/periods.py:117), in-cycle spend
# is projected at the whole-period burn rate (forecasting.period_average_
# projection) and carries the naive ±15% band (forecasting.projection_band),
# the fixed/discretionary split comes from projection_breakdown, and the
# budget verdict from budget_status. Legacy empty state (forecast.py:71-73):
# no expenses -> forecast_depth is None.

def _salary(uid, d, amount=3000.0, source="Primary Salary",
            income_type="Salary"):
    db.add_income(uid, {"date": d, "source": source,
                        "income_type": income_type, "actual": amount,
                        "actual_eur": amount, "currency": "EUR"})


_DEPTH_KEYS = {"cycle_start", "cycle_end", "cycle_anchored", "days_in_period",
               "days_elapsed", "days_remaining", "spent_so_far_eur",
               "daily_avg_eur", "projected_total_eur", "lower_eur",
               "upper_eur", "band_basis", "method", "salary_eur",
               "fixed_eur", "discretionary_eur",
               "under_fixed", "budget_total_eur", "on_track",
               "over_under_eur", "target_per_day_eur"}

_SUB_KEYS = {"description", "category", "amount_eur", "months_seen",
             "avg_gap_days", "cadence", "amount_change_pct",
             "price_change_narrative", "last_date", "price", "price_currency",
             "monthly_price", "monthly_eur", "bills"}


def test_insights_forecast_depth_mirrors_the_salary_cycle_engine(users):
    from domain.periods import compute_salary_cycle
    import forecasting as fc

    user_id = users[0]
    today = date.today()
    salary_day = today - timedelta(days=10)
    _salary(user_id, salary_day)
    for offset, amount in ((1, 40.0), (2, 25.0), (10, 35.0)):
        _expense(user_id, salary_day + timedelta(days=offset), "Food", amount)
    db.add_recurring(user_id, {"category": "Bills", "description": "Internet",
                               "amount": 30.0, "amount_eur": 30.0,
                               "currency": "EUR", "active": True})

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2099-01"}).json()

    depth = body["forecast_depth"]
    assert set(depth) == _DEPTH_KEYS
    # Anchor: latest salary entry wins over the 10th (legacy forecast.py:56-58).
    assert depth["cycle_anchored"] is True
    assert depth["cycle_start"] == salary_day.isoformat()
    assert depth["cycle_end"] == compute_salary_cycle(
        today, 10, salary_day)[1].isoformat()
    days_in_period, days_elapsed, days_remaining = fc.period_days(
        salary_day, date.fromisoformat(depth["cycle_end"]), today)
    assert (depth["days_in_period"], depth["days_elapsed"],
            depth["days_remaining"]) == (days_in_period, days_elapsed,
                                         days_remaining)
    # Burn rate + band, derived by hand from the engine primitives.
    daily_avg, projected = fc.period_average_projection(100.0, days_elapsed,
                                                        days_in_period)
    lower, upper = fc.projection_band(projected)
    assert depth["spent_so_far_eur"] == 100.0
    assert depth["daily_avg_eur"] == round(daily_avg, 2)
    assert depth["projected_total_eur"] == round(projected, 2)
    assert depth["lower_eur"] == round(lower, 2)
    assert depth["upper_eur"] == round(upper, 2)
    assert depth["band_basis"] == "naive_15pct"
    assert depth["lower_eur"] < depth["projected_total_eur"] \
        < depth["upper_eur"]
    # Fixed = active recurring total; discretionary flexes the rest.
    assert depth["fixed_eur"] == 30.0
    assert depth["discretionary_eur"] == round(projected - 30.0, 2)
    assert depth["under_fixed"] is False
    # No budget set -> legacy budget_status semantics: on_track with
    # over_under == projected and a zero daily target.
    assert depth["budget_total_eur"] == 0.0
    assert depth["on_track"] is True
    assert depth["over_under_eur"] == round(projected, 2)
    assert depth["target_per_day_eur"] == 0.0


def test_insights_forecast_depth_budget_verdict_uses_settings(users):
    user_id = users[0]
    today = date.today()
    salary_day = today - timedelta(days=10)
    _salary(user_id, salary_day)
    _expense(user_id, salary_day + timedelta(days=1), "Food", 90.0)
    db.save_settings(user_id, {"monthly_budget": 50.0})

    with _client(user_id) as client:
        depth = client.get(_INSIGHTS).json()["forecast_depth"]

    # 90 spent over 11 elapsed days projects past the 50 budget -> overspend
    # risk with the legacy target-per-day pacing hint.
    assert depth["budget_total_eur"] == 50.0
    assert depth["on_track"] is False
    assert depth["over_under_eur"] == round(
        depth["projected_total_eur"] - 50.0, 2)
    assert depth["target_per_day_eur"] == round(
        (50.0 - 90.0) / max(depth["days_remaining"], 1), 2)


def test_insights_forecast_depth_falls_back_to_the_10th_without_salary(users):
    from domain.periods import compute_salary_cycle
    import forecasting as fc

    user_id = users[0]
    today = date.today()
    _expense(user_id, today, "Food", 60.0)   # always inside the fallback cycle

    with _client(user_id) as client:
        depth = client.get(_INSIGHTS).json()["forecast_depth"]

    start, end = compute_salary_cycle(today, 10)
    days_in_period, days_elapsed, days_remaining = fc.period_days(
        start, end, today)
    _, projected = fc.period_average_projection(60.0, days_elapsed,
                                                days_in_period)
    assert depth["cycle_anchored"] is False
    assert depth["cycle_start"] == start.isoformat()
    assert depth["cycle_end"] == end.isoformat()
    assert depth["spent_so_far_eur"] == 60.0
    assert depth["projected_total_eur"] == round(projected, 2)
    assert depth["days_elapsed"] == days_elapsed


def test_insights_forecast_depth_is_none_without_expenses(users):
    with _client(users[0]) as client:
        body = client.get(_INSIGHTS).json()

    # Legacy empty state (forecast.py:71-73) degrades to None, not zeros.
    assert body["forecast_depth"] is None


def test_insights_forecast_depth_degrades_to_none_on_backend_error(users,
                                                                   monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("projection backend exploded")

    monkeypatch.setattr(finance, "forecast_depth", explode)
    with _client(users[0]) as client:
        response = client.get(_INSIGHTS)

    assert response.status_code == 200
    assert response.json()["forecast_depth"] is None


# ── Subscription watch (Wave-8D: read-only legacy parity) ────────────────────
#
# Mirrors the legacy Insights subscription watch (insights.py:523-536):
# forecasting.detect_subscriptions rows (description, months_seen,
# avg_gap_days, amount, price-change narrative) serialized read-only. The
# legacy "Add"-to-recurring ACTION (insights.py:539-558) is a mutation and
# is deliberately NOT part of this slice.

def test_insights_subscriptions_detected_with_cadence_and_amount_stats(users):
    user_id = users[0]
    # Same merchant monthly x4 with an amount rise on the last charge.
    for index, (year, month) in enumerate(((2026, 1), (2026, 2), (2026, 3),
                                           (2026, 4))):
        _expense(user_id, date(year, month, 5), "Fun",
                 10.0 if index < 3 else 20.0, "Spotify Premium")

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-04"}).json()

    subs = body["subscriptions"]
    assert len(subs) == 1
    assert set(subs[0]) == _SUB_KEYS
    assert subs[0] == {
        "description": "Spotify Premium",
        "category": "Fun",
        "amount_eur": 20.0,                       # the price now (NJO-166)
        "price": 20.0,
        "price_currency": "EUR",
        "monthly_price": 20.0,
        "monthly_eur": 20.0,
        "bills": [],
        "months_seen": 4,
        "avg_gap_days": 30.0,                     # (31 + 28 + 31) / 3
        "cadence": "monthly",
        "amount_change_pct": 100.0,               # the last payment
        "price_change_narrative":
            "Spotify Premium appears to have increased from €10.00 to €20.00 on 2026-04-05.",
        "last_date": "2026-04-05",
    }


def test_insights_subscriptions_give_the_price_now_in_its_currency(users):
    """"Add" makes a recurring bill of `price` in `price_currency`."""
    user_id = users[0]
    for index in range(6):
        for name, amount, currency, rate in (
                ("Netflix", 10.0 if index < 5 else 13.0, "EUR", 1.0),
                ("Github", 10.0 if index < 5 else 12.0, "USD", 0.8 + index / 50),
                ("Power company", (52.0, 48.0, 61.0, 55.0, 47.0, 66.0)[index], "EUR", 1.0)):
            db.add_expense(user_id, {
                "date": date(2026, 1 + index, 5), "category": "Fun", "description": name,
                "amount": amount, "currency": currency, "amount_eur": round(amount * rate, 2)})

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-06"}).json()

    assert {row["description"]: (row["price"], row["price_currency"], row["amount_eur"])
            for row in body["subscriptions"]} == {
        "Netflix": (13.0, "EUR", 13.0),
        "Github": (12.0, "USD", 10.8),            # at the rate of the last payment
        "Power company": (53.5, "EUR", 53.5),     # it varies: the median
    }


def test_insights_subscriptions_need_three_or_more_charges(users):
    user_id = users[0]
    for day in (date(2026, 2, 5), date(2026, 3, 5)):
        _expense(user_id, day, "Fun", 12.0, "Spotify")

    with _client(user_id) as client:
        body = client.get(_INSIGHTS).json()

    assert body["subscriptions"] == []


def test_insights_subscriptions_mixed_rows_never_serialize_nan_narrative(users):
    """A response MIXING a price-change subscription with a no-change one
    must keep the no-change narrative None: pandas infers the str dtype for
    the mixed None/str column and turns None into NaN, which is truthy —
    without the pd.isna guard the wire served the literal string "nan"
    (live-found by the verifier; the all-None case can't catch it because
    an all-None column keeps the object dtype)."""
    user_id = users[0]
    for index, (year, month) in enumerate(((2026, 1), (2026, 2), (2026, 3),
                                           (2026, 4))):
        _expense(user_id, date(year, month, 5), "Fun",
                 10.0 if index < 3 else 20.0, "Spotify Premium")
    for month in (1, 2, 3, 4):
        _expense(user_id, date(2026, month, 5), "Fun", 9.99, "GymPass")

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-04"}).json()

    by_name = {row["description"]: row for row in body["subscriptions"]}
    assert set(by_name) == {"Spotify Premium", "GymPass"}
    assert by_name["GymPass"]["price_change_narrative"] is None
    assert by_name["GymPass"]["amount_change_pct"] == 0.0
    assert by_name["Spotify Premium"]["price_change_narrative"] == (
        "Spotify Premium appears to have increased from €10.00 to €20.00 on 2026-04-05.")


def test_insights_subscriptions_most_recent_first_and_capped_by_limit(users):
    user_id = users[0]
    for month in (1, 2, 3, 4):
        _expense(user_id, date(2026, month, 15), "Fun", 9.99, "Netflix")
    for month in (2, 3, 4):
        _expense(user_id, date(2026, month, 5), "Fun", 12.0, "Spotify")

    with _client(user_id) as client:
        body = client.get(_INSIGHTS, params={"period": "2026-04"}).json()
        capped = client.get(_INSIGHTS, params={"period": "2026-04",
                                               "limit": 1}).json()

    # detect_subscriptions sorts by last_date desc; the shared limit caps.
    assert [row["description"] for row in body["subscriptions"]] == \
        ["Netflix", "Spotify"]
    assert [row["description"] for row in capped["subscriptions"]] == \
        ["Netflix"]
    assert capped["subscriptions"][0]["amount_eur"] == 9.99
    assert capped["subscriptions"][0]["price_change_narrative"] is None


def test_insights_subscriptions_degrade_to_empty_on_backend_error(users,
                                                                  monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("detection backend exploded")

    monkeypatch.setattr(finance, "subscriptions", explode)
    with _client(users[0]) as client:
        response = client.get(_INSIGHTS)

    assert response.status_code == 200
    assert response.json()["subscriptions"] == []


def test_insights_forecast_depth_and_subscriptions_are_user_scoped(users):
    first, second = users
    today = date.today()
    _salary(first, today - timedelta(days=10))
    _expense(first, today - timedelta(days=9), "Fun", 12.0, "Netflix")
    _expense(first, today - timedelta(days=9) - timedelta(days=31), "Fun",
             12.0, "Netflix")
    _expense(first, today - timedelta(days=9) - timedelta(days=62), "Fun",
             12.0, "Netflix")

    with _client(first) as client:
        mine = client.get(_INSIGHTS).json()
    with _client(second) as client:
        theirs = client.get(_INSIGHTS).json()

    assert mine["forecast_depth"] is not None
    assert [row["description"] for row in mine["subscriptions"]] == ["Netflix"]
    assert theirs["forecast_depth"] is None
    assert theirs["subscriptions"] == []


# ── The other forecast methods, model quality and savings scenario (NJO-47) ──

_CYCLE = _INSIGHTS + "/cycle"


@pytest.mark.parametrize("method", ["average", "recent", "model"])
def test_forecast_methods(users, method):
    user_id, today = users[0], date.today()
    _salary(user_id, today - timedelta(days=12), 1234.0)
    first = today.replace(day=1)
    for back in range(1, 9):
        first = (first - timedelta(days=1)).replace(day=1)
        for category, amount in (("Food", 200.0 + 17 * back),
                                 ("Travel", 90.0 + 40 * (back % 3))):
            _expense(user_id, first + timedelta(days=3), category, amount)
    _expense(user_id, today, "Food", 70.0)
    _expense(user_id, today - timedelta(days=11), "Food", 20.0)
    db.add_recurring(user_id, {"category": "Bills", "description": "Internet",
                               "amount": 60.0, "amount_eur": 60.0,
                               "currency": "EUR", "active": True})
    with _client(user_id) as client:
        depth = client.get(_CYCLE, params={"method": method}).json()
        model = client.get(_INSIGHTS).json()["forecast"]
    assert depth["method"] == method
    assert depth["salary_eur"] == 1234.0
    assert depth["lower_eur"] < depth["projected_total_eur"] < depth["upper_eur"]
    if method == "model":
        assert model["metrics"] and model["by_category"]
        assert model["backtest_origins"] and model["selection_reason"]


def test_the_model_method_falls_back_to_the_average_without_history(users):
    _expense(users[0], date.today(), "Food", 60.0)
    with _client(users[0]) as client:
        average = client.get(_CYCLE).json()
        assert average["method"] == "average"
        assert client.get(_CYCLE, params={"method": "model"}).json() == average
        assert client.get(_CYCLE, params={"method": "magic"}).status_code == 422


def test_a_salary_in_another_currency_is_converted(users):
    _expense(users[0], date.today(), "Food", 60.0)
    db.save_settings(users[0], {
        "salary_amount": 117000.0, "salary_currency": "RSD",
        "currency_rates": {"RSD": 117.0},
        "rates_updated_at": datetime.now(timezone.utc)})
    with _client(users[0]) as client:
        assert client.get(_CYCLE).json()["salary_eur"] == 1000.0


# ── Cards, category comparison and AI summary (NJO-52) ───────────────────────

def test_the_overview(users):
    user_id, today = users[0], date.today()
    last_month = today.replace(day=1) - timedelta(days=5)
    _salary(user_id, last_month, 900.0)
    _salary(user_id, today, 1000.0)
    _expense(user_id, last_month, "Food", 100.0)
    _expense(user_id, last_month, "Travel", 50.0)
    _expense(user_id, today, "Food", 150.0)
    _expense(user_id, today, "Entertainment", 30.0, "Cinema")
    db.save_settings(user_id, {"monthly_budget": 120.0, "fun_money": 40.0,
                               "travel_budget": 500.0})
    db.add_savings(user_id, {"date": last_month, "goal_name": "Car",
                             "target": 1000.0, "target_eur": 1000.0,
                             "deposited": 100.0, "deposited_eur": 100.0,
                             "currency": "EUR"})
    db.add_recurring(user_id, {"category": "Bills", "description": "Internet",
                               "amount": 30.0, "amount_eur": 30.0,
                               "currency": "EUR", "active": True})
    with _client(user_id) as client:
        body = client.get(_INSIGHTS + "/overview").json()

    texts = [card["text"] for card in body["cards"]]
    for start in ("You've spent **€180.00** this month", "Your biggest spend",
                  "**Car**: Balance", "You've already exceeded",
                  "You're saving **82%**", "Top spending this month",
                  "Your fixed costs are **€30.00/month**", "Raise detected!",
                  "Income this month is led by", "Fun money on track",
                  "Travel budget: **€"):
        assert any(text.startswith(start) for text in texts), start
    assert {c["category"]: (c["current_eur"], c["previous_eur"], c["direction"])
            for c in body["categories"]} == {
        "Food": (150.0, 100.0, "up"), "Entertainment": (30.0, 0.0, "up"),
        "Travel": (0.0, 50.0, "down")}


def test_the_cards_use_the_display_currency(users):
    """NJO-59."""
    _expense(users[0], date.today(), "Food", 150.0)
    db.save_settings(users[0], {
        "default_currency": "RSD", "currency_rates": {"RSD": 100.0},
        "rates_updated_at": datetime.now()})
    with _client(users[0]) as client:
        body = client.get(_INSIGHTS + "/overview").json()
    texts = [card["text"] for card in body["cards"]]
    assert any(text.startswith("You've spent **15,000 din**") for text in texts)
    # The numbers of the API stay in EUR; the page converts them.
    assert body["categories"][0]["current_eur"] == 150.0


def test_expenses_without_a_category_do_not_break_the_page(users):
    """NJO-53: there is no "biggest spend" card then."""
    today = date.today()
    _expense(users[0], today, None, 40.0)
    db.add_income(users[0], {"date": today, "income_type": None,
                             "actual": 90.0, "actual_eur": 90.0})
    with _client(users[0]) as client:
        assert client.get(_INSIGHTS).status_code == 200
        response = client.get(_INSIGHTS + "/overview")
    assert response.status_code == 200, response.text
    texts = [card["text"] for card in response.json()["cards"]]
    assert any(text.startswith("You've spent **€40.00**") for text in texts)
    assert not any("biggest spend" in text for text in texts)


def test_the_overview_of_a_new_user_is_empty(users):
    with _client(users[0]) as client:
        assert client.get(_INSIGHTS + "/overview").json() == {
            "cards": [], "categories": []}


def test_the_summary_uses_the_saved_api_family_and_says_why_it_failed(
        users, monkeypatch):
    import ai.orchestrator
    from ai.providers.base import GenerationResult
    from crypto import encrypt_str

    _expense(users[0], date.today(), "Food", 60.0, "Mail me@example.test")
    db.save_settings(users[0], {"ai_provider": "api", "ai_api_kind": "gemini",
                               "ai_api_key_enc": encrypt_str("test-key")})
    seen = []

    class Provider:
        def generate(self, request):
            seen.append(request.user)
            return answer

    def provider(settings):
        seen.append(settings["ai_api_kind"])
        return Provider()

    monkeypatch.setattr(ai.orchestrator, "_get_provider", provider)
    with _client(users[0]) as client:
        answer = GenerationResult("You spent 60 EUR.", "")
        assert client.post(_INSIGHTS + "/summary").json() == {
            "summary": "You spent 60 EUR.", "message": None}
        assert seen[0] == "gemini"
        assert "Spent this month: 60.0 EUR" in seen[1]
        answer = GenerationResult(None, "The provider refused the key.")
        assert client.post(_INSIGHTS + "/summary").json() == {
            "summary": None, "message": "The provider refused the key."}
