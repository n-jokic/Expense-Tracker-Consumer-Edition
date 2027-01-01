"""Wave 5G unit G1 — desktop Wealth read surface (GET /api/web/v1/wealth).

Bare-app FastAPI tests mirroring tests/test_desktop_plan_terms.py: the route
modules (server/desktop/wealth.py + server/desktop/plan.py for the term
provenance check) are registered on a stub app with a stub principal. Reads
carry no CSRF dependency; pydantic rejections use the project
VALIDATION_ERROR envelope (response.json()["error"]["code"]).

Coordinator decision (Option A): /wealth REMOVED TermAccountItem/
term_accounts — the canonical term read is GET /plan/savings/terms (slice
5E), whose value math (current_value_eur/maturity_value_eur/days_left/
matured) this file pins as the Wealth page's term-section data source. The
RECOMMENDED enrichment is pinned too: HoldingItem.value_eur is computed
with the SAME rates conversion as finance_queries.get_portfolio_metrics
(643-663) — quantity * last_price-in-EUR, the legacy portfolio table's
Value column (app_pages/portfolio.py:286-300).
"""

from datetime import date, timedelta

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import db
import services.commands as cmd
import services.finance_queries as fq
import services.savings_commands as sc
from services.portfolio_commands import record_portfolio_buy
from auth import hash_password
from domain.errors import validation_error as _validation_error

JAN1 = date(2026, 1, 1)
TODAY = date.today()

_WEALTH_FIELDS = {"as_of", "net_worth_eur", "unallocated_eur", "savings_eur", "locked_eur",
                  "portfolio_eur", "debt_eur", "holdings"}
_HOLDING_FIELDS = {"id", "symbol", "name", "quantity", "currency",
                   "cost_eur", "last_price", "last_price_date", "value_eur",
                   "no_rate"}


def _user(suffix: str) -> int:
    username = f"wealth_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), username)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, _validation_error)

    def web_current_user() -> dict[str, int]:
        return {"user_id": user_id}

    def require_csrf(request: Request,
                     user: dict[str, int] = Depends(web_current_user)
                     ) -> dict[str, int]:
        if not request.headers.get("X-CSRF-Token"):
            raise HTTPException(status_code=403, detail={
                "code": "CSRF_INVALID",
                "message": "CSRF token is missing or invalid"})
        return user

    from server.desktop.plan import register_plan_routes
    from server.desktop.wealth import register_wealth_routes
    register_wealth_routes(app, web_current_user)
    register_plan_routes(app, web_current_user, require_csrf)
    return TestClient(app)


def _income(user_id, amount, d=JAN1, source="Salary"):
    db.add_income(user_id, {
        "date": d, "source": source, "income_type": source,
        "budgeted": amount, "budgeted_eur": amount,
        "actual": amount, "actual_eur": amount, "currency": "EUR", "notes": "",
    })


def _seed_goal(user_id, goal="Car", amount=1500.0):
    """Income + a service-level goal deposit (unallocated->goal, FIN-04)."""
    _income(user_id, amount + 500.0)
    cmd.deposit_to_goal(user_id, goal, amount, entry_date=JAN1)


def _open_term(user_id, goal="Car", name="CD-12", amount=400.0,
               annual_rate_pct=3.0, start=None, maturity=None):
    """A locked term through the OWNING service wrapper (5E), not the wire."""
    outcome = sc.open_term(
        user_id, goal_name=goal, name=name, amount=amount,
        annual_rate_pct=annual_rate_pct,
        start_date=start or date(2026, 1, 1),
        maturity_date=maturity or date(2027, 6, 30))
    assert outcome.changed is True
    return outcome.affected_ids[0]


# ── KPI parity vs finance_queries.get_net_worth on a seeded real user ────────

def test_wealth_kpi_parity_with_get_net_worth_and_shape():
    db.init_db()
    user_id = _user("kpi")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        _seed_goal(user_id, amount=1500.0)
        _open_term(user_id, amount=400.0)                     # locked term
        record_portfolio_buy(user_id, symbol="VWCE", quantity=10.0,
                             price=130.0, trade_date=JAN1,
                             name="FTSE All-World")
        db.add_loan(user_id, {                                # active debt
            "name": "Car loan", "principal": 1000.0,
            "principal_eur": 1000.0, "annual_rate": 5.0,
            "start_date": date(2026, 1, 1), "term_months": 12,
            "status": "active",
        })
        with _client(user_id) as client:
            response = client.get("/api/web/v1/wealth")
        assert response.status_code == 200
        body = response.json()

        # Option A: term_accounts is REMOVED; exact top-level shape pin.
        assert "term_accounts" not in body
        assert set(body) == _WEALTH_FIELDS
        assert body["as_of"] == TODAY.isoformat()

        # every KPI is byte-identical to the canonical read the page mirrors
        expected = fq.get_net_worth(user_id)
        for key in ("net_worth_eur", "unallocated_eur", "savings_eur", "locked_eur",
                    "portfolio_eur", "debt_eur"):
            assert body[key] == pytest.approx(expected[key], abs=0.005), key
        assert body["debt_eur"] > 0.0            # the loan is on the sheet
        assert body["locked_eur"] > 400.0        # accrued, not just principal

        assert len(body["holdings"]) == 1
        assert set(body["holdings"][0]) == _HOLDING_FIELDS
    finally:
        db.delete_user_account(user_id)


# ── Cash in the net worth (NJO-136) ──────────────────────────────────────────

def test_net_worth_includes_cash_and_only_real_changes_move_it():
    from services import home_queries

    db.init_db()
    user_id = _user("cash")

    def check(net_worth, cash):
        with _client(user_id) as client:
            body = client.get("/api/web/v1/wealth").json()
        assert body["net_worth_eur"] == pytest.approx(net_worth, abs=0.005)
        assert body["unallocated_eur"] == pytest.approx(cash, abs=0.005)
        # the parts on the page add up to the total
        assert body["unallocated_eur"] + body["savings_eur"] + body["portfolio_eur"] \
            - body["debt_eur"] == pytest.approx(net_worth, abs=0.005)
        home = home_queries.overview(user_id, fq.Period(TODAY.replace(day=1), TODAY + timedelta(days=1)))
        assert home["net_worth_eur"] == body["net_worth_eur"]

    try:
        db.add_expense(user_id, {
            "date": TODAY, "category": "Food", "subcategory": "", "description": "Lunch",
            "amount": 50.0, "currency": "EUR", "amount_eur": 50.0, "notes": ""})
        check(-50, cash=-50)  # expenses without an income: not hidden
        _income(user_id, 10050.0, d=TODAY)
        check(10000, cash=10000)
        db.add_loan(user_id, {
            "name": "Car loan", "principal": 5000.0, "principal_eur": 5000.0,
            "annual_rate": 5.0, "start_date": TODAY, "term_months": 12, "status": "active",
            # On the payment day the new loan already has a month of interest (NJO-189).
            "payment_day": (TODAY + timedelta(days=1)).day})
        check(10000, cash=15000)
        cmd.deposit_to_goal(user_id, "Car", 3000.0, entry_date=TODAY)
        check(10000, cash=12000)
        _open_term(user_id, amount=1000.0, start=TODAY, maturity=TODAY + timedelta(days=365))
        check(10000, cash=12000)  # from the goal, not from the cash
        record_portfolio_buy(user_id, symbol="VWCE", quantity=10.0, price=130.0, trade_date=TODAY)
        check(10000, cash=10700)
    finally:
        db.delete_user_account(user_id)


# ── Holdings rows: echo, limit cap, value_eur conversion ─────────────────────

def test_wealth_holdings_echo_limit_cap_and_value_eur_conversion():
    db.init_db()
    user_id = _user("holdings")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        # three symbols; db.get_holdings orders symbol ASC → the cap keeps
        # AAPL, MSFT. AAPL was bought at fx 2.5 (cost 240 EUR) while the
        # market rate is 2.0, so value_eur (300) differs from cost_eur.
        record_portfolio_buy(user_id, symbol="AAPL", quantity=4.0,
                             price=150.0, trade_date=JAN1, currency="USD",
                             fx_rate=2.5, name="Apple Inc.")
        record_portfolio_buy(user_id, symbol="MSFT", quantity=2.0,
                             price=400.0, trade_date=JAN1)
        record_portfolio_buy(user_id, symbol="VWCE", quantity=10.0,
                             price=130.0, trade_date=JAN1)
        with _client(user_id) as client:
            full = client.get("/api/web/v1/wealth")
            capped = client.get("/api/web/v1/wealth", params={"limit": 2})
        assert full.status_code == capped.status_code == 200

        rows = full.json()["holdings"]
        assert [r["symbol"] for r in rows] == ["AAPL", "MSFT", "VWCE"]
        by_symbol = {r["symbol"]: r for r in rows}
        aapl, msft, vwce = by_symbol["AAPL"], by_symbol["MSFT"], by_symbol["VWCE"]

        # rows echo the recorded state (cost via fx at buy, last price, name)
        assert aapl["quantity"] == 4.0 and aapl["currency"] == "USD"
        assert aapl["last_price"] == 150.0
        assert aapl["cost_eur"] == pytest.approx(240.0, abs=0.01)
        assert aapl["name"] == "Apple Inc."
        assert aapl["last_price_date"] == JAN1.isoformat()
        assert msft["cost_eur"] == pytest.approx(800.0, abs=0.01)
        assert vwce["cost_eur"] == pytest.approx(1300.0, abs=0.01)

        # value_eur: SAME conversion as finance_queries.get_portfolio_metrics
        # — EUR rows price straight through, USD divides by the rate.
        assert aapl["value_eur"] == pytest.approx(4.0 * 150.0 / 2.0, abs=0.01)
        assert msft["value_eur"] == pytest.approx(2.0 * 400.0, abs=0.01)
        assert vwce["value_eur"] == pytest.approx(10.0 * 130.0, abs=0.01)
        # the KPI is the same sum (legacy portfolio Value column parity)
        assert full.json()["portfolio_eur"] == pytest.approx(
            sum(r["value_eur"] for r in rows), abs=0.01)

        # limit caps the echoed rows (1..100, default 50)
        capped_rows = capped.json()["holdings"]
        assert [r["symbol"] for r in capped_rows] == ["AAPL", "MSFT"]
    finally:
        db.delete_user_account(user_id)


# ── Term deposits: absent from /wealth, served by /plan/savings/terms ────────

def test_wealth_has_no_terms_and_plan_terms_serves_the_term_section():
    """The Wealth page's Term deposits section reads /plan/savings/terms: the
    response carries the legacy term-card math (current/maturity value, days
    left, matured) that /wealth deliberately no longer duplicates."""
    from finance import accrued_value, maturity_value

    db.init_db()
    user_id = _user("terms")
    try:
        _seed_goal(user_id, goal="Emergency", amount=1500.0)
        start_a, mat_a = TODAY - timedelta(days=200), TODAY + timedelta(days=300)
        start_b, mat_b = TODAY - timedelta(days=500), TODAY - timedelta(days=100)
        _open_term(user_id, goal="Emergency", name="Future", amount=1000.0,
                   annual_rate_pct=3.0, start=start_a, maturity=mat_a)
        _open_term(user_id, goal="Emergency", name="Ripe", amount=400.0,
                   annual_rate_pct=2.0, start=start_b, maturity=mat_b)
        with _client(user_id) as client:
            wealth = client.get("/api/web/v1/wealth")
            terms = client.get("/api/web/v1/plan/savings/terms")
        assert wealth.status_code == terms.status_code == 200

        # /wealth never duplicates the term rows — not even as an empty list
        assert "term_accounts" not in wealth.json()

        body = terms.json()
        by_name = {t["name"]: t for t in body["terms"]}
        future, ripe = by_name["Future"], by_name["Ripe"]

        assert future["matured"] is False
        assert future["days_left"] == (mat_a - TODAY).days
        assert future["current_value_eur"] == pytest.approx(
            accrued_value(1000.0, 3.0, start_a, TODAY), abs=0.005)
        assert future["maturity_value_eur"] == pytest.approx(
            maturity_value(1000.0, 3.0, start_a, mat_a), abs=0.005)
        assert future["status"] == "active"

        assert ripe["matured"] is True
        assert ripe["days_left"] == (mat_b - TODAY).days   # negative
        assert ripe["current_value_eur"] == pytest.approx(
            accrued_value(400.0, 2.0, start_b, mat_b), abs=0.005)
        assert ripe["maturity_value_eur"] == pytest.approx(
            maturity_value(400.0, 2.0, start_b, mat_b), abs=0.005)

        # /wealth's locked_eur KPI stays parity with the same accrual read
        assert wealth.json()["locked_eur"] == pytest.approx(
            body["locked_eur"], abs=0.005)
        assert body["locked_eur"] == pytest.approx(
            fq.get_locked_savings(user_id), abs=0.005)
    finally:
        db.delete_user_account(user_id)


def test_terms_count_pins_post_cap_length_at_limit_below_rows():
    """count == post-cap length: with 3 term rows and limit=2, count is 2 —
    the count describes the RENDERED terms, never the pre-cap row total."""
    db.init_db()
    user_id = _user("count")
    try:
        _seed_goal(user_id, amount=1500.0)
        _open_term(user_id, name="A", amount=100.0)
        _open_term(user_id, name="B", amount=200.0)
        _open_term(user_id, name="C", amount=300.0)
        with _client(user_id) as client:
            full = client.get("/api/web/v1/plan/savings/terms")
            limited = client.get("/api/web/v1/plan/savings/terms",
                                 params={"limit": 2})
        assert full.status_code == limited.status_code == 200
        assert len(full.json()["terms"]) == 3
        assert full.json()["count"] == 3
        assert len(limited.json()["terms"]) == 2
        assert limited.json()["count"] == 2     # count == rendered rows
    finally:
        db.delete_user_account(user_id)


# ── Isolation + transport validation ─────────────────────────────────────────

def test_wealth_two_user_isolation():
    db.init_db()
    first, second = _user("iso-a"), _user("iso-b")
    try:
        _seed_goal(first, amount=1500.0)
        _open_term(first, amount=400.0)
        record_portfolio_buy(first, symbol="VWCE", quantity=10.0,
                             price=130.0, trade_date=JAN1)
        _seed_goal(second, amount=300.0)
        record_portfolio_buy(second, symbol="MSFT", quantity=2.0,
                             price=400.0, trade_date=JAN1)
        with _client(first) as client:
            body_a = client.get("/api/web/v1/wealth").json()
            terms_a = client.get("/api/web/v1/plan/savings/terms").json()
        with _client(second) as client:
            body_b = client.get("/api/web/v1/wealth").json()
            terms_b = client.get("/api/web/v1/plan/savings/terms").json()

        assert [h["symbol"] for h in body_a["holdings"]] == ["VWCE"]
        assert body_a["locked_eur"] > 0.0                  # A's term is A's
        assert [h["symbol"] for h in body_b["holdings"]] == ["MSFT"]
        assert body_b["locked_eur"] == 0.0                 # B never sees A's
        assert terms_a["count"] == 1 and terms_b["count"] == 0
        assert body_a["savings_eur"] != body_b["savings_eur"]
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


def test_wealth_bad_limit_is_validation_envelope():
    db.init_db()
    user_id = _user("limit")
    try:
        with _client(user_id) as client:
            for bad in ({"limit": 0}, {"limit": 101}, {"limit": -3}):
                response = client.get("/api/web/v1/wealth", params=bad)
                assert response.status_code == 422
                assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        db.delete_user_account(user_id)
