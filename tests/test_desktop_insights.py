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

from datetime import date, timedelta
import math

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

_INSIGHTS = "/api/web/v1/insights"
_SEVERITIES = {"high", "medium", "low"}
_MODELS = {"last_month", "mean_3", "mean_6", "ewma", "ets"}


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
    register_insights_routes(app, lambda: {"user_id": user_id})
    return TestClient(app)


def _expense(uid, d, category, amount, description="x"):
    db.add_expense(uid, {"date": d, "category": category,
                         "description": description, "amount": amount,
                         "currency": "EUR", "amount_eur": amount})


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
                     "selection_reason": "baseline (no history)"},
        "anomalies": [],
    }


def test_insights_section_field_sets_are_exact(users):
    with _client(users[0]) as client:
        body = client.get(_INSIGHTS, params={"period": "2099-01"}).json()

    assert set(body) == {"period", "trend", "top_categories",
                         "unusual_expenses", "forecast", "anomalies"}
    assert set(body["period"]) == {"start", "end_exclusive"}
    assert set(body["trend"]) == {"current_eur", "previous_eur",
                                  "change_pct", "direction"}
    assert set(body["forecast"]) == {"total_eur", "lower_eur", "upper_eur",
                                     "fallback", "history_months",
                                     "selected_model", "selection_reason"}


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
