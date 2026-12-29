"""Wave 5E-1 — desktop Plan savings terms & interest backend.

Bare-app FastAPI tests mirroring tests/test_desktop_plan_savings.py: the
route module is registered on a stub app with a stub principal and a stub
CSRF dependency. Envelope codes are read from response.json()["detail"]["code"];
pydantic rejections use the project VALIDATION_ERROR envelope.

The service under test (services/savings_commands.py term/interest wrappers)
owns the ENTIRE idempotency lifecycle via services/idempotency.run_idempotent
(default release_on_error=True — the 5E-0b _PostCommitGuard keeps claims on
post-commit failures as an engine invariant) and delegates every write to the
FIN-04/05 commands in services/commands.py. Legacy Streamlit behavior stays
byte-identical (proven by tests/test_savings_commands.py /
tests/test_term_payout.py); the desktop path additionally stores CONSISTENT
native triples on the term debit / settlement credit (backlog #38 fixes #1/#2).
"""

from datetime import date, timedelta
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import db
import services.commands as cmd
from auth import hash_password
from domain.errors import validation_error as _validation_error
from tests.desktop_client import FreshPageClient

JAN1 = date(2026, 1, 1)
TODAY = date.today()


def _user(suffix: str) -> int:
    username = f"plan_terms_{suffix}"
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
    register_plan_routes(app, web_current_user, require_csrf)
    return FreshPageClient(app, user_id)


def _income(user_id, amount, d=JAN1, source="Salary"):
    db.add_income(user_id, {
        "date": d, "source": source, "income_type": source,
        "budgeted": amount, "budgeted_eur": amount,
        "actual": amount, "actual_eur": amount, "currency": "EUR", "notes": "",
    })


def _rows(user_id, include_deleted=False):
    return db.get_savings(user_id, include_deleted=include_deleted)


def _accounts(user_id, include_deleted=False):
    return db.get_savings_accounts(user_id, include_deleted=include_deleted)


def _goal(client: TestClient, name="Car", deposit=400.0, **extra):
    body = {"goal_name": name, "initial_deposit": {"amount": deposit}}
    body.update(extra)
    return client.post("/api/web/v1/plan/savings/goals",
                       headers={"X-CSRF-Token": "t"}, json=body)


def _open_term(client: TestClient, goal_name="Car", name="CD-12", amount=250.0,
               currency="EUR", annual_rate_pct=3.0, start="2026-01-01",
               maturity="2027-01-01", notes="", key=None, **extra):
    body = {"goal_name": goal_name, "name": name, "amount": amount,
            "currency": currency, "annual_rate_pct": annual_rate_pct,
            "start_date": start, "maturity_date": maturity, "notes": notes}
    body.update(extra)
    headers = {"X-CSRF-Token": "t"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/api/web/v1/plan/savings/terms",
                       headers=headers, json=body)


def _term_post(client: TestClient, account_id: str, action: str, key=None,
               body=None):
    headers = {"X-CSRF-Token": "t"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(f"/api/web/v1/plan/savings/terms/{account_id}/{action}",
                       headers=headers, json=body if body is not None else {})


# ── GET /plan/savings/terms ───────────────────────────────────────────────────

_TERM_FIELDS = {"amount", "early_annual_rate", "revision",
                "id", "goal_name", "name", "amount_eur", "currency",
                "annual_rate", "current_value_eur", "maturity_value_eur",
                "days_left", "matured", "status", "start_date",
                "maturity_date"}


def test_get_terms_math_fields_locked_parity_and_limit():
    from finance import accrued_value, maturity_value
    import services.finance_queries as fq

    db.init_db()
    user_id = _user("list")
    try:
        _income(user_id, 2000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=1500.0).status_code == 200
            start_a, mat_a = TODAY - timedelta(days=200), TODAY + timedelta(days=300)
            start_b, mat_b = TODAY - timedelta(days=500), TODAY - timedelta(days=100)
            assert _open_term(client, name="Future", amount=1000.0,
                              annual_rate_pct=3.0,
                              start=start_a.isoformat(),
                              maturity=mat_a.isoformat()).status_code == 200
            assert _open_term(client, name="Ripe", amount=400.0,
                              annual_rate_pct=2.0,
                              start=start_b.isoformat(),
                              maturity=mat_b.isoformat()).status_code == 200
        # legacy no-dates account (db.add_savings_account allows None dates)
        db.add_savings_account(user_id, {
            "goal_name": "Car", "name": "Undated", "amount": 300.0,
            "currency": "EUR", "amount_eur": 300.0, "annual_rate": 1.0,
            "start_date": None, "maturity_date": None, "status": "active",
        })
        with _client(user_id) as client:
            response = client.get("/api/web/v1/plan/savings/terms")
            limited = client.get("/api/web/v1/plan/savings/terms",
                                 params={"limit": 2})
            over = client.get("/api/web/v1/plan/savings/terms",
                              params={"limit": 101})
            under = client.get("/api/web/v1/plan/savings/terms",
                               params={"limit": 0})
        assert response.status_code == 200
        body = response.json()
        # ordering parity: maturity_date ASC nullslast (db.get_savings_accounts)
        assert [t["name"] for t in body["terms"]] == ["Ripe", "Future",
                                                      "Undated"]
        assert set(body["terms"][0]) == _TERM_FIELDS
        ripe, future, undated = body["terms"]

        assert ripe["matured"] is True
        assert ripe["days_left"] == (mat_b - TODAY).days     # negative
        assert ripe["current_value_eur"] == pytest.approx(
            accrued_value(400.0, 2.0, start_b, mat_b), abs=0.005)
        assert ripe["maturity_value_eur"] == pytest.approx(
            maturity_value(400.0, 2.0, start_b, mat_b), abs=0.005)
        assert ripe["status"] == "active"
        assert ripe["goal_name"] == "Car"
        assert ripe["start_date"] == start_b.isoformat()
        assert ripe["maturity_date"] == mat_b.isoformat()

        assert future["matured"] is False
        assert future["days_left"] == (mat_a - TODAY).days
        assert future["current_value_eur"] == pytest.approx(
            accrued_value(1000.0, 3.0, start_a, TODAY), abs=0.005)
        assert future["maturity_value_eur"] == pytest.approx(
            maturity_value(1000.0, 3.0, start_a, mat_a), abs=0.005)

        # no-dates parity: principal, no accrual, no days
        assert undated["days_left"] is None
        assert undated["matured"] is False
        assert undated["current_value_eur"] == 300.0
        assert undated["maturity_value_eur"] == 300.0

        # locked parity with finance_queries.get_locked_savings (471-484):
        # closed accounts excluded, no-date accounts count at principal.
        assert body["count"] == 3
        assert body["locked_eur"] == pytest.approx(
            fq.get_locked_savings(user_id), abs=0.005)
        assert body["locked_eur"] == pytest.approx(
            accrued_value(400.0, 2.0, start_b, mat_b)
            + accrued_value(1000.0, 3.0, start_a, TODAY) + 300.0, abs=0.01)

        assert limited.status_code == 200
        assert len(limited.json()["terms"]) == 2
        assert limited.json()["count"] == 2
        for bad in (over, under):
            assert bad.status_code == 422
            assert bad.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        db.delete_user_account(user_id)


def test_get_terms_shows_closed_then_excludes_trashed():
    db.init_db()
    user_id = _user("list-closed")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=600.0).status_code == 200
            opened = _open_term(client, amount=200.0)
            assert opened.status_code == 200
            account_id = opened.json()["affected_ids"][0]
            assert _term_post(client, account_id, "settle").status_code == 200
            closed_list = client.get("/api/web/v1/plan/savings/terms").json()
            assert _term_post(client, account_id, "archive").status_code == 200
            trashed_list = client.get("/api/web/v1/plan/savings/terms").json()
        # a settled (closed) term stays listed but never locks
        assert closed_list["count"] == 1
        assert closed_list["terms"][0]["status"] == "closed"
        assert closed_list["locked_eur"] == 0.0
        # the archived (trashed) term disappears entirely
        assert trashed_list["terms"] == []
        assert trashed_list["count"] == 0
        assert trashed_list["locked_eur"] == 0.0
    finally:
        db.delete_user_account(user_id)


# ── Open term ─────────────────────────────────────────────────────────────────

def test_open_term_zero_sum_debits_once():
    db.init_db()
    user_id = _user("open")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            before_unallocated = client.get(
                "/api/web/v1/plan/savings/goals").json()["unallocated_eur"]
            before_revision = db.get_data_revision(user_id)
            response = _open_term(client, amount=250.0)
        assert response.status_code == 200, response.json()
        body = response.json()
        assert body["changed"] is True
        assert body["message"] == "Term deposit opened."
        assert len(body["affected_ids"]) == 1
        assert body["revision"] == db.get_data_revision(user_id)
        assert body["revision"] > before_revision

        frame = _rows(user_id)
        debits = frame[frame["deposited_eur"] < 0]
        assert len(debits) == 1                      # EXACTLY one debit
        assert debits.iloc[0]["deposited_eur"] == -250.0
        assert str(debits.iloc[0]["id"]) != body["affected_ids"][0]
        accounts = _accounts(user_id)
        assert len(accounts) == 1
        acc = accounts.iloc[0]
        assert str(acc["id"]) == body["affected_ids"][0]
        assert acc["amount"] == 250.0
        assert acc["amount_eur"] == 250.0
        assert float(acc["annual_rate"]) == 3.0
        assert acc["status"] == "active"

        with _client(user_id) as client:
            goals = client.get("/api/web/v1/plan/savings/goals").json()
        assert goals["goals"][0]["balance_eur"] == 150.0   # 400 - 250 locked
        # zero-sum: liquid allocation dropped 250, term allocation grew 250
        assert goals["unallocated_eur"] == pytest.approx(before_unallocated,
                                                         abs=0.005)
    finally:
        db.delete_user_account(user_id)


def test_open_term_non_eur_pins_consistent_native_triple_on_debit():
    """REQUIRED-B sync fix #1 (backlog #38): the open-term goal debit stores
    deposited=-NATIVE (never -amount_eur), so sync's derived-pair recompute
    cannot double-convert the leg."""
    db.init_db()
    user_id = _user("open-usd")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            response = _open_term(client, amount=100.0, currency="USD",
                                  annual_rate_pct=3.0)
        assert response.status_code == 200, response.json()
        frame = _rows(user_id)
        debit = frame[frame["deposited_eur"] < 0].iloc[0]
        # the CONSISTENT native triple on the debit
        assert debit["deposited"] == -100.0           # native, NOT -50.0
        assert debit["currency"] == "USD"
        assert debit["deposited_eur"] == -50.0
        acc = _accounts(user_id).iloc[0]
        assert acc["amount"] == 100.0                 # native on the account
        assert acc["currency"] == "USD"
        assert acc["amount_eur"] == 50.0

        # sync's derived-pair recompute agrees with the stored triple
        from sync_core import _recompute_derived_eur
        clean = {"deposited": -100.0, "currency": "USD"}
        _recompute_derived_eur("savings", clean, {"USD": 2.0})
        assert clean["deposited_eur"] == -50.0

        with _client(user_id) as client:
            goals = client.get("/api/web/v1/plan/savings/goals").json()
        assert goals["goals"][0]["balance_eur"] == 350.0
    finally:
        db.delete_user_account(user_id)


def test_open_term_unknown_goal_404_and_insufficient_funds_exact():
    """Decision (a): an unknown goal is 404 GOAL_NOT_FOUND (mirroring rename/
    archive); INSUFFICIENT_FUNDS is reserved for a KNOWN goal with too little
    principal — with the exact FIN-04 message and NOTHING written."""
    db.init_db()
    user_id = _user("open-guards")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=100.0).status_code == 200
            unknown = _open_term(client, goal_name="Ghost", amount=50.0)
            insufficient = _open_term(client, amount=250.0)
        assert unknown.status_code == 404
        detail = unknown.json()["detail"]
        assert detail["code"] == "GOAL_NOT_FOUND"
        assert detail["message"] == "Goal 'Ghost' not found."
        assert insufficient.status_code == 422
        detail = insufficient.json()["detail"]
        assert detail["code"] == "INSUFFICIENT_FUNDS"
        assert detail["message"] == (
            "Goal 'Car' holds 100.00 € — cannot lock 250.00 € into a term "
            "deposit.")
        assert _accounts(user_id).empty               # NOTHING written
        assert len(_rows(user_id)) == 1               # only the create row
    finally:
        db.delete_user_account(user_id)


def test_open_term_validation_rejections_exact_messages():
    db.init_db()
    user_id = _user("open-exact")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=500.0).status_code == 200
            inverted = _open_term(client, start="2027-01-01",
                                  maturity="2026-01-01")
            rate_high = _open_term(client, annual_rate_pct=250.0)
            rate_low = _open_term(client, annual_rate_pct=-1.0)
            no_name = _open_term(client, name="")
            blank_name = _open_term(client, name="   ")
            bad_currency = _open_term(client, currency="XXX")
        for response, message in (
                (inverted, "Maturity date must be after the start date."),
                (rate_high, "Annual rate must be between 0 and 100."),
                (rate_low, "Annual rate must be between 0 and 100."),
                (no_name, "The term account needs a name."),
                (blank_name, "The term account needs a name."),
        ):
            assert response.status_code == 422, response.json()
            detail = response.json()["detail"]
            assert detail["code"] == "MUTATION_REJECTED"
            assert detail["message"] == message
        assert bad_currency.status_code == 422
        assert bad_currency.json()["detail"]["code"] == "UNSUPPORTED_CURRENCY"
        assert _accounts(user_id).empty
        assert len(_rows(user_id)) == 1
    finally:
        db.delete_user_account(user_id)


def test_open_term_caps_after_conversion():
    db.init_db()
    user_id = _user("open-cap")
    db.save_settings(user_id, {"currency_rates": {"USD": 0.5}})  # 1 USD = 2 EUR
    try:
        _income(user_id, 3_000_000.0)
        # seed the goal at service level (the WIRE create caps deposits at
        # 1M EUR; the term cap is what is under test here)
        cmd.deposit_to_goal(user_id, "Rich", 2_000_000.0, entry_date=JAN1)
        with _client(user_id) as client:
            over = _open_term(client, goal_name="Rich", amount=600_000.0,
                              currency="USD")
            at_cap = _open_term(client, goal_name="Rich", amount=500_000.0,
                                currency="USD", name="CapCD")
        assert over.status_code == 422
        assert over.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert "within (0, 1,000,000] EUR" in over.json()["detail"]["message"]
        assert at_cap.status_code == 200, at_cap.json()
        acc = _accounts(user_id).iloc[0]
        assert acc["amount_eur"] == 1_000_000.0
    finally:
        db.delete_user_account(user_id)


def test_open_term_has_no_early_rate_on_the_wire():
    """Decision (b): early_annual_rate is NOT part of the open payload —
    legacy leaves it NULL; early withdrawal is principal-only unless a rate
    was agreed out-of-band (the settle wrapper still honors a stored one)."""
    db.init_db()
    user_id = _user("open-early")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=300.0).status_code == 200
            response = _open_term(client, amount=100.0,
                                  early_annual_rate=2.5)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
    finally:
        db.delete_user_account(user_id)


# ── Settle term ───────────────────────────────────────────────────────────────

def test_settle_matured_pays_full_term_rate():
    """Payout math parity with test_term_payout.py:48-56 — matured pays the
    full term value minus principal (monthly compounding), booked as income
    and credited to the goal in the one atomic settlement."""
    from finance import maturity_value

    db.init_db()
    user_id = _user("settle-matured")
    start, maturity = date(2025, 1, 1), date(2026, 1, 1)
    try:
        _income(user_id, 2000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=1000.0).status_code == 200
            opened = _open_term(client, name="CD-12", amount=1000.0,
                                annual_rate_pct=12.0,
                                start=start.isoformat(),
                                maturity=maturity.isoformat())
            assert opened.status_code == 200
            account_id = opened.json()["affected_ids"][0]
            response = _term_post(client, account_id, "settle")
        assert response.status_code == 200, response.json()
        assert response.json()["message"] == "Term deposit settled."
        assert response.json()["changed"] is True

        expected_interest = maturity_value(1000.0, 12.0, start, maturity) - 1000.0
        incomes = db.get_income(user_id)
        interest = incomes[incomes["source"] == "Term interest"]
        assert len(interest) == 1
        assert float(interest.iloc[0]["actual_eur"]) == pytest.approx(
            expected_interest, abs=0.01)
        frame = _rows(user_id)
        credit = frame[frame["settlement_ref"].fillna("")
                       .str.startswith(f"term-settle:{account_id}:p")]
        assert len(credit) == 1
        assert credit.iloc[0]["deposited_eur"] == 1000.0
        assert credit.iloc[0]["date"].date() == maturity   # payout on maturity
        acc = _accounts(user_id).iloc[0]
        assert acc["status"] == "closed"
        # goal balance: 1000 - 1000 (locked) + 1000 (principal) + interest
        assert frame[frame["goal_name"] == "Car"]["deposited_eur"].sum() == \
            pytest.approx(1000.0 + expected_interest, abs=0.01)
    finally:
        db.delete_user_account(user_id)


def test_settle_early_without_agreed_rate_is_principal_only():
    db.init_db()
    user_id = _user("settle-early")
    start = TODAY - timedelta(days=90)
    maturity = TODAY + timedelta(days=275)
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            opened = _open_term(client, amount=250.0, annual_rate_pct=12.0,
                                start=start.isoformat(),
                                maturity=maturity.isoformat())
            account_id = opened.json()["affected_ids"][0]
            response = _term_post(client, account_id, "settle")
        assert response.status_code == 200, response.json()
        incomes = db.get_income(user_id)
        assert incomes[incomes["source"] == "Term interest"].empty
        frame = _rows(user_id)
        goal_rows = frame[frame["goal_name"] == "Car"]
        assert goal_rows["deposited_eur"].sum() == pytest.approx(400.0,
                                                                 abs=0.005)
        assert _accounts(user_id).iloc[0]["status"] == "closed"
    finally:
        db.delete_user_account(user_id)


def test_settle_early_with_out_of_band_agreed_rate_accrues_simple_daily():
    """test_term_payout.py:58-66 parity: an early rate agreed OUT-OF-BAND
    (legacy raw-edit; decision (b) keeps it off the wire) still governs the
    early payout — simple ACT/365, one day per day held."""
    db.init_db()
    user_id = _user("settle-early-rate")
    start = TODAY - timedelta(days=60)
    maturity = TODAY + timedelta(days=305)
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=1000.0).status_code == 200
            opened = _open_term(client, amount=1000.0, annual_rate_pct=12.0,
                                start=start.isoformat(),
                                maturity=maturity.isoformat())
            account_id = opened.json()["affected_ids"][0]
        # the out-of-band agreement (documented legacy seam)
        db.update_savings_account(user_id, account_id,
                                  {"early_annual_rate": 2.0})
        with _client(user_id) as client:
            response = _term_post(client, account_id, "settle")
        assert response.status_code == 200, response.json()
        days_held = (TODAY - start).days
        expected = 1000.0 * 0.02 / 365 * days_held
        interest = db.get_income(user_id)
        interest = interest[interest["source"] == "Term interest"]
        assert len(interest) == 1
        assert float(interest.iloc[0]["actual_eur"]) == pytest.approx(
            expected, abs=0.01)
    finally:
        db.delete_user_account(user_id)


def test_settle_non_eur_principal_credit_consistent_triple():
    """REQUIRED-B sync fix #2 (backlog #38): the settlement principal credit
    stores deposited=+NATIVE with the account's currency, so the triple is
    consistent for sync's derived-pair recompute."""
    db.init_db()
    user_id = _user("settle-usd")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            opened = _open_term(client, amount=100.0, currency="USD",
                                annual_rate_pct=3.0,
                                maturity=(TODAY + timedelta(days=365)
                                          ).isoformat())
            account_id = opened.json()["affected_ids"][0]
            response = _term_post(client, account_id, "settle")
        assert response.status_code == 200, response.json()
        frame = _rows(user_id)
        credit = frame[frame["settlement_ref"].fillna("")
                       .str.startswith(f"term-settle:{account_id}:p")]
        assert len(credit) == 1
        assert credit.iloc[0]["deposited"] == 100.0    # native, NOT 50.0
        assert credit.iloc[0]["currency"] == "USD"
        assert credit.iloc[0]["deposited_eur"] == 50.0
    finally:
        db.delete_user_account(user_id)


def test_settle_replay_and_noop_parity_never_double_credits():
    db.init_db()
    user_id = _user("settle-replay")
    start, maturity = date(2025, 1, 1), date(2026, 1, 1)
    try:
        _income(user_id, 2000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=1000.0).status_code == 200
            opened = _open_term(client, amount=500.0, annual_rate_pct=6.0,
                                start=start.isoformat(),
                                maturity=maturity.isoformat())
            account_id = opened.json()["affected_ids"][0]
            key = {"key": "term-settle-1"}
            first = _term_post(client, account_id, "settle", **key)
            replay = _term_post(client, account_id, "settle", **key)
            again = _term_post(client, account_id, "settle")
            unknown = _term_post(client, str(UUID(int=42)), "settle")
        assert first.status_code == 200, first.json()
        assert replay.status_code == 200
        assert replay.json() == first.json()          # byte-identical replay
        assert again.status_code == 200               # keyed-less retry no-ops
        assert again.json()["changed"] is False
        assert again.json()["affected_ids"] == [account_id]
        assert unknown.status_code == 200             # unknown id no-op parity
        assert unknown.json()["changed"] is False
        assert unknown.json()["affected_ids"] == []
        # credited EXACTLY once: one principal credit, one interest income
        frame = _rows(user_id)
        assert len(frame[frame["settlement_ref"].fillna("")
                         .str.startswith(f"term-settle:{account_id}")]) == 2
        interest = db.get_income(user_id)
        interest = interest[interest["source"] == "Term interest"]
        assert len(interest) == 1
    finally:
        db.delete_user_account(user_id)


def test_settle_trashed_valueless_account_is_noop_nothing_written():
    """PIN (backlog #48): a trashed (soft-deleted) ≤ €0.005 term account is
    NOT settleable through the wire — the delegate ignores is_deleted, so
    settling used to close the trashed account with a principal-only credit
    in the legacy inconsistent triple. Settle is the changed=false no-op
    parity instead: the account stays trashed and active, nothing is
    written, the goal is untouched; live accounts keep settling normally."""
    db.init_db()
    user_id = _user("settle-trash")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
        # a valueless (exactly €0.005) ACTIVE USD term account — the only
        # shape the wire archive accepts into the trash without a settle
        account_id = db.add_savings_account(user_id, {
            "goal_name": "Car", "name": "Dust", "amount": 0.01,
            "currency": "USD", "amount_eur": 0.005, "annual_rate": 3.0,
            "start_date": JAN1, "maturity_date": date(2027, 1, 1),
            "status": "active",
        })
        with _client(user_id) as client:
            assert _term_post(client, account_id, "archive").status_code == 200
            before_sum = float(_rows(user_id)["deposited_eur"].sum())
            response = _term_post(client, account_id, "settle")
        assert response.status_code == 200, response.json()
        assert response.json()["changed"] is False
        assert response.json()["message"] == "Term deposit settled."
        assert response.json()["affected_ids"] == []
        # stays trashed, never closed
        trashed = _accounts(user_id, include_deleted=True)
        assert len(trashed) == 1
        assert bool(trashed.iloc[0]["is_deleted"]) is True
        assert trashed.iloc[0]["status"] == "active"
        # nothing written: no settlement legs, goal sum unchanged
        frame = _rows(user_id)
        assert float(frame["deposited_eur"].sum()) == pytest.approx(
            before_sum, abs=0.005)
        assert frame[frame["settlement_ref"].fillna("")
                     .str.startswith(f"term-settle:{account_id}")].empty
        # no legacy-shape credit: no USD row at all in the goal ledger
        assert frame[frame["currency"] == "USD"].empty
        incomes = db.get_income(user_id)
        assert incomes[incomes["source"] == "Term interest"].empty

        # active accounts are unaffected: a live account still settles with
        # the consistent native triple (zero-sum pool holds); maturity is
        # pinned unconditionally future so the settle always takes the
        # early/principal-only branch regardless of the real clock
        with _client(user_id) as client:
            before_unallocated = client.get(
                "/api/web/v1/plan/savings/goals").json()["unallocated_eur"]
            opened = _open_term(client, name="Live", amount=100.0,
                                maturity="2099-01-01")
            assert opened.status_code == 200, opened.json()
            live_id = opened.json()["affected_ids"][0]
            live = _term_post(client, live_id, "settle")
            goals = client.get("/api/web/v1/plan/savings/goals").json()
        assert live.status_code == 200, live.json()
        assert live.json()["changed"] is True
        frame = _rows(user_id)
        credit = frame[frame["settlement_ref"].fillna("")
                       .str.startswith(f"term-settle:{live_id}:p")]
        assert len(credit) == 1
        assert credit.iloc[0]["deposited"] == 100.0
        assert credit.iloc[0]["currency"] == "EUR"
        assert credit.iloc[0]["deposited_eur"] == 100.0
        # zero-sum: open locked 100, settle released it back
        assert goals["unallocated_eur"] == pytest.approx(before_unallocated,
                                                         abs=0.005)
    finally:
        db.delete_user_account(user_id)


# ── Archive / restore term ────────────────────────────────────────────────────

def test_archive_active_guard_exact_then_settled_archives():
    db.init_db()
    user_id = _user("archive-term")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            opened = _open_term(client, name="CD-12", amount=200.0)
            account_id = opened.json()["affected_ids"][0]
            active = _term_post(client, account_id, "archive")
        assert active.status_code == 422
        detail = active.json()["detail"]
        assert detail["code"] == "MUTATION_REJECTED"
        assert detail["message"] == (
            "'CD-12' is an active term holding 200.00 €. Withdraw (settle) "
            "it first — deleting it would lose track of the money.")
        assert len(_accounts(user_id)) == 1          # guard refused: still live

        with _client(user_id) as client:
            assert _term_post(client, account_id, "settle").status_code == 200
            before = db.get_data_revision(user_id)
            archived = _term_post(client, account_id, "archive")
            unknown = _term_post(client, str(UUID(int=7)), "archive")
        assert archived.status_code == 200, archived.json()
        assert archived.json()["message"] == "Term deposit archived."
        assert archived.json()["changed"] is True
        assert archived.json()["revision"] >= before
        trashed = _accounts(user_id, include_deleted=True)
        assert bool(trashed.iloc[0]["is_deleted"]) is True
        assert unknown.status_code == 200             # unknown id no-op parity
        assert unknown.json()["changed"] is False
        assert unknown.json()["affected_ids"] == []
    finally:
        db.delete_user_account(user_id)


def test_restore_happy_guards_exact_and_noops():
    db.init_db()
    user_id = _user("restore-term")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, goal_name="Keep", deposit=400.0).status_code \
                == 200
            opened = _open_term(client, goal_name="Keep", name="CD",
                                amount=100.0)
            account_id = opened.json()["affected_ids"][0]
            assert _term_post(client, account_id, "settle").status_code == 200
            assert _term_post(client, account_id, "archive").status_code == 200
            before = db.get_data_revision(user_id)
            restored = _term_post(client, account_id, "restore")
            again = _term_post(client, account_id, "restore")
            unknown = _term_post(client, str(UUID(int=9)), "restore")
        assert restored.status_code == 200, restored.json()
        assert restored.json()["message"] == "Term deposit restored."
        assert restored.json()["changed"] is True
        assert restored.json()["revision"] >= before
        assert restored.json()["affected_ids"] == [account_id]
        assert again.status_code == 200               # not trashed → no-op
        assert again.json()["changed"] is False
        assert unknown.status_code == 200             # unknown id no-op
        assert unknown.json()["changed"] is False
        assert bool(_accounts(user_id).iloc[0]["is_deleted"]) is False
    finally:
        db.delete_user_account(user_id)


def test_restore_rejects_active_value_in_trash_exact_message():
    db.init_db()
    user_id = _user("restore-active")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            opened = _open_term(client, name="Locked", amount=200.0)
            account_id = opened.json()["affected_ids"][0]
        # trash the ACTIVE account directly (the only path that produces a
        # value-holding account in the trash — the wire archive refuses it)
        assert db.soft_delete_savings_account(user_id, account_id)
        with _client(user_id) as client:
            response = _term_post(client, account_id, "restore")
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "MUTATION_REJECTED"
        assert detail["message"] == (
            "'Locked' is an active term holding 200.00 € — it cannot be "
            "restored from the trash (restoring it would re-lock money its "
            "goal has already released). Withdraw (settle) it through the "
            "term flow first.")
    finally:
        db.delete_user_account(user_id)


def test_restore_rejects_orphan_under_deleted_goal_exact_message():
    db.init_db()
    user_id = _user("restore-orphan")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, goal_name="Gone", deposit=400.0).status_code \
                == 200
            opened = _open_term(client, goal_name="Gone", name="CD",
                                amount=200.0)
            account_id = opened.json()["affected_ids"][0]
        assert db.soft_delete_savings_account(user_id, account_id)
        with _client(user_id) as client:
            # empty and archive the goal so the account would be an orphan
            assert client.post("/api/web/v1/plan/savings/withdraw",
                               headers={"X-CSRF-Token": "t"},
                               json={"goal_name": "Gone",
                                     "amount": 200.0}).status_code == 200
            assert client.post("/api/web/v1/plan/savings/goals/archive",
                               headers={"X-CSRF-Token": "t"},
                               json={"goal_name": "Gone"}).status_code == 200
            response = _term_post(client, account_id, "restore")
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "MUTATION_REJECTED"
        assert detail["message"] == (
            "The goal 'Gone' of term deposit 'CD' no longer exists — it "
            "cannot be restored from the trash (its money would be "
            "orphaned). Restore the goal's entries first.")
    finally:
        db.delete_user_account(user_id)


# ── Interest posting ──────────────────────────────────────────────────────────

def _seed_365_goal(user_id, goal="G", amount=1000.0, when=date(2025, 1, 1)):
    cmd.deposit_to_goal(user_id, goal, amount, entry_date=when,
                        interest_rate=3.65)


def test_interest_post_acceptance_rerun_noop_and_goals_posted_only():
    """FIN-04 acceptance over HTTP: €1,000 @ 3.65% for all of January → €3.10
    posted once; the rerun is a changed=false no-op; GET goals stays
    posted-only (pending accrual never inflates the wire totals)."""
    db.init_db()
    user_id = _user("interest")
    try:
        _income(user_id, 1000.0)
        _seed_365_goal(user_id)
        with _client(user_id) as client:
            posted = client.post("/api/web/v1/plan/savings/interest/post",
                                 headers={"X-CSRF-Token": "t"},
                                 json={"asof": "2025-01-31"})
            rerun = client.post("/api/web/v1/plan/savings/interest/post",
                                headers={"X-CSRF-Token": "t"},
                                json={"asof": "2025-01-31"})
            goals = client.get("/api/web/v1/plan/savings/goals").json()
        assert posted.status_code == 200, posted.json()
        assert posted.json()["message"] == "Interest posted."
        assert posted.json()["changed"] is True
        assert len(posted.json()["affected_ids"]) == 1
        interest = db.get_income(user_id)
        interest = interest[interest["source"] == "Savings interest"]
        assert len(interest) == 1
        assert float(interest.iloc[0]["actual_eur"]) == pytest.approx(
            3.10, abs=0.005)
        assert rerun.status_code == 200
        assert rerun.json()["message"] == "No interest due."
        assert rerun.json()["changed"] is False

        frame = _rows(user_id)
        assert float(frame["pending_interest_eur"].sum()) > 0.0  # display-only
        assert goals["interest_total_eur"] == pytest.approx(3.10, abs=0.005)
        assert goals["goals"][0]["balance_eur"] == pytest.approx(1003.10,
                                                                 abs=0.005)
    finally:
        db.delete_user_account(user_id)


def test_interest_post_two_user_goal_name_isolation():
    db.init_db()
    first, second = _user("iso-a"), _user("iso-b")
    try:
        _income(first, 1000.0)
        _income(second, 500.0)
        _seed_365_goal(first, goal="Shared", amount=1000.0)
        _seed_365_goal(second, goal="Shared", amount=500.0)
        with _client(first) as client:
            posted = client.post("/api/web/v1/plan/savings/interest/post",
                                 headers={"X-CSRF-Token": "t"},
                                 json={"asof": "2025-01-31"})
            first_goals = client.get("/api/web/v1/plan/savings/goals").json()
        assert posted.status_code == 200, posted.json()
        assert first_goals["goals"][0]["balance_eur"] == pytest.approx(
            1003.10, abs=0.005)
        # user-scoped accrual markers: the other user's Shared is untouched
        assert _rows(second)["deposited_eur"].sum() == pytest.approx(
            500.0, abs=0.005)
        second_interest = db.get_income(second)
        assert second_interest[second_interest["source"]
                               == "Savings interest"].empty
        with _client(second) as client:
            own = client.post("/api/web/v1/plan/savings/interest/post",
                              headers={"X-CSRF-Token": "t"},
                              json={"asof": "2025-01-31"})
            second_goals = client.get("/api/web/v1/plan/savings/goals").json()
        assert own.status_code == 200, own.json()
        assert second_goals["goals"][0]["balance_eur"] == pytest.approx(
            501.55, abs=0.005)
        assert _rows(first)["deposited_eur"].sum() == pytest.approx(
            1003.10, abs=0.005)                      # first user unmoved
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


def test_interest_post_rejects_future_asof_exact_message():
    """PIN (backlog #47): an asof beyond today is a 422 MUTATION_REJECTED
    with the exact typed message — unearned accrual must never book as
    realized income; nothing is written and today/past dates keep posting
    (the €3.10 January seed posts normally right after the rejection)."""
    db.init_db()
    user_id = _user("interest-future")
    try:
        _income(user_id, 1000.0)
        _seed_365_goal(user_id)
        future = (TODAY + timedelta(days=1)).isoformat()
        with _client(user_id) as client:
            response = client.post("/api/web/v1/plan/savings/interest/post",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"asof": future})
        assert response.status_code == 422, response.json()
        detail = response.json()["detail"]
        assert detail["code"] == "MUTATION_REJECTED"
        assert detail["message"] == (
            "Interest cannot be posted for a future date.")
        # NOTHING written by the rejected attempt
        frame = _rows(user_id)
        assert frame[frame["accrual_key"].notna()].empty
        assert float(frame["deposited_eur"].sum()) == pytest.approx(
            1000.0, abs=0.005)
        incomes = db.get_income(user_id)
        assert incomes[incomes["source"] == "Savings interest"].empty
        # today/past unaffected: the past month still posts its €3.10
        with _client(user_id) as client:
            posted = client.post("/api/web/v1/plan/savings/interest/post",
                                 headers={"X-CSRF-Token": "t"},
                                 json={"asof": "2025-01-31"})
        assert posted.status_code == 200, posted.json()
        assert posted.json()["message"] == "Interest posted."
        assert posted.json()["changed"] is True
        credits = _rows(user_id)[lambda f: f["accrual_key"].notna()]
        assert len(credits) == 1
        assert float(credits.iloc[0]["deposited_eur"]) == pytest.approx(
            3.10, abs=0.005)
    finally:
        db.delete_user_account(user_id)


def test_interest_post_earlier_asof_after_later_post_never_double_books():
    """PIN (security gate, money surface): posting interest for an EARLIER
    `asof` after a LATER month was already posted must be a changed=false
    no-op. The old posted-accrual filter counted only marker rows dated
    ≤ asof, so an earlier window could not see the later-dated posting that
    had already consumed its accrual and re-booked it under a fresh monthly
    marker — repeatable for every distinct past month (unbounded savings /
    income inflation): €1,000 @ 3.65% since 2025-01-01 posts €60.80 for
    2026-08 (608 incl. terminal day), then re-booked €60.70 again for
    2026-07. Same-month retries stay marker-idempotent, distinct earlier
    months stay no-ops, and a future asof is still the 422 typed rejection."""
    db.init_db()
    user_id = _user("interest-earlier")
    try:
        _income(user_id, 1000.0)
        _seed_365_goal(user_id)                      # €1,000 @ 3.65%, 2025-01-01
        with _client(user_id) as client:
            def _post(ymd):
                return client.post("/api/web/v1/plan/savings/interest/post",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"asof": ymd})

            # (a) in-order August posting — exact locked math, unchanged:
            # 2025-01-01 → 2026-08-31 is 607 days + the terminal day = 608
            # days × €0.10 = €60.80, booked once under marker …:G:2026-08.
            posted = _post("2026-08-31")
            assert posted.status_code == 200, posted.json()
            assert posted.json()["message"] == "Interest posted."
            assert posted.json()["changed"] is True
            assert len(posted.json()["affected_ids"]) == 1
            interest = db.get_income(user_id)
            interest = interest[interest["source"] == "Savings interest"]
            assert len(interest) == 1
            assert float(interest.iloc[0]["actual_eur"]) == pytest.approx(
                60.80, abs=0.005)
            credits = _rows(user_id)[lambda f: f["accrual_key"].notna()]
            assert len(credits) == 1
            assert credits.iloc[0]["date"].date().isoformat() == "2026-08-31"
            assert str(credits.iloc[0]["accrual_key"]).endswith(":G:2026-08")

            # (b) EARLIER asof — the fix pin: the window is already fully
            # covered by the later-dated €60.80 posting (true cumulative
            # accrual through 2026-07-31 is €57.70 < €60.80), so this must
            # be a no-op: changed=false, nothing written, zero-sum pool
            # unmoved (one income row €60.80; savings = €1,000 + €60.80).
            earlier = _post("2026-07-31")
            assert earlier.status_code == 200, earlier.json()
            assert earlier.json()["message"] == "No interest due."
            assert earlier.json()["changed"] is False
            assert earlier.json()["affected_ids"] == []
            # a distinct second earlier month must not book either — the
            # old defect was REPEATABLE per distinct past month
            earlier2 = _post("2026-06-30")
            assert earlier2.status_code == 200, earlier2.json()
            assert earlier2.json()["changed"] is False

            # (c) same-month retry of (a) stays marker-idempotent
            retry = _post("2026-08-31")
            assert retry.status_code == 200, retry.json()
            assert retry.json()["message"] == "No interest due."
            assert retry.json()["changed"] is False

            # (d) future asof still the typed 422 (backlog #47 pin parity)
            future = (TODAY + timedelta(days=1)).isoformat()
            rejected = _post(future)
            assert rejected.status_code == 422, rejected.json()
            assert rejected.json()["detail"]["code"] == "MUTATION_REJECTED"
            assert rejected.json()["detail"]["message"] == (
                "Interest cannot be posted for a future date.")

        # net effect over every call above: EXACTLY the August posting
        interest = db.get_income(user_id)
        interest = interest[interest["source"] == "Savings interest"]
        assert len(interest) == 1
        assert float(interest.iloc[0]["actual_eur"]) == pytest.approx(
            60.80, abs=0.005)
        frame = _rows(user_id)
        credits = frame[frame["accrual_key"].notna()]
        assert len(credits) == 1
        assert float(credits.iloc[0]["deposited_eur"]) == pytest.approx(
            60.80, abs=0.005)
        assert float(frame["deposited_eur"].sum()) == pytest.approx(
            1060.80, abs=0.005)                      # €1,000 seed + €60.80 once
    finally:
        db.delete_user_account(user_id)


# ── Idempotency: committed replays + key reuse ────────────────────────────────

def test_open_term_idempotency_replay_and_key_reuse():
    db.init_db()
    user_id = _user("idem-open")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            first = _open_term(client, amount=100.0, key="term-open-1")
            replay = _open_term(client, amount=100.0, key="term-open-1")
            mismatch = _open_term(client, amount=99.0, key="term-open-1",
                                  name="Other")
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert len(_accounts(user_id)) == 1
        assert len(_rows(user_id)) == 2               # create + ONE debit
    finally:
        db.delete_user_account(user_id)


def test_settle_idempotency_replay():
    db.init_db()
    user_id = _user("idem-settle")
    start, maturity = date(2025, 1, 1), date(2026, 1, 1)
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=500.0).status_code == 200
            account_id = _open_term(client, amount=200.0,
                                    annual_rate_pct=4.0,
                                    start=start.isoformat(),
                                    maturity=maturity.isoformat()
                                    ).json()["affected_ids"][0]
            first = _term_post(client, account_id, "settle",
                               key="term-settle-r")
            replay = _term_post(client, account_id, "settle",
                                key="term-settle-r")
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        frame = _rows(user_id)
        assert len(frame[frame["settlement_ref"].fillna("")
                         .str.startswith(f"term-settle:{account_id}")]) == 2
    finally:
        db.delete_user_account(user_id)


def test_interest_post_idempotency_replay():
    db.init_db()
    user_id = _user("idem-interest")
    try:
        _income(user_id, 1000.0)
        _seed_365_goal(user_id)
        with _client(user_id) as client:
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "int-1"}
            first = client.post("/api/web/v1/plan/savings/interest/post",
                                headers=headers, json={"asof": "2025-01-31"})
            replay = client.post("/api/web/v1/plan/savings/interest/post",
                                 headers=headers, json={"asof": "2025-01-31"})
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        credits = _rows(user_id)[lambda f: f["accrual_key"].notna()]
        assert len(credits) == 1
    finally:
        db.delete_user_account(user_id)


# ── Architecture gate pins: deterministic rejection → same 422 again ─────────

def test_open_term_same_key_retry_after_rejection_rejects_again():
    """PIN: open's InsufficientFunds raises in-session PRE-commit → the claim
    is released (default release_on_error=True) → the same-key retry
    re-executes and sees the SAME 422, never a burned 409."""
    db.init_db()
    user_id = _user("retry-open")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=100.0).status_code == 200
            first = _open_term(client, amount=250.0, key="retry-open-1")
            retry = _open_term(client, amount=250.0, key="retry-open-1")
        assert first.status_code == retry.status_code == 422
        assert first.json()["detail"] == retry.json()["detail"]
        assert retry.json()["detail"]["code"] == "INSUFFICIENT_FUNDS"
        assert _accounts(user_id).empty               # nothing written, twice
        assert len(_rows(user_id)) == 1
    finally:
        db.delete_user_account(user_id)


def test_archive_term_same_key_retry_after_guard_rejects_again():
    db.init_db()
    user_id = _user("retry-archive")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            account_id = _open_term(client, amount=100.0
                                    ).json()["affected_ids"][0]
            first = _term_post(client, account_id, "archive",
                               key="retry-arch-1")
            retry = _term_post(client, account_id, "archive",
                               key="retry-arch-1")
        assert first.status_code == retry.status_code == 422
        assert first.json()["detail"] == retry.json()["detail"]
        assert retry.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert "active term holding" in retry.json()["detail"]["message"]
        assert not bool(_accounts(user_id).iloc[0]["is_deleted"])
    finally:
        db.delete_user_account(user_id)


def test_restore_term_same_key_retry_after_guard_rejects_again():
    db.init_db()
    user_id = _user("retry-restore")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            account_id = _open_term(client, name="Locked",
                                    amount=200.0
                                    ).json()["affected_ids"][0]
        assert db.soft_delete_savings_account(user_id, account_id)
        with _client(user_id) as client:
            first = _term_post(client, account_id, "restore",
                               key="retry-res-1")
            retry = _term_post(client, account_id, "restore",
                               key="retry-res-1")
        assert first.status_code == retry.status_code == 422
        assert first.json()["detail"] == retry.json()["detail"]
        assert retry.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert bool(_accounts(user_id, include_deleted=True)
                    .iloc[0]["is_deleted"])   # stayed trashed, never restored
    finally:
        db.delete_user_account(user_id)


# ── Architecture gate pins: post-commit failure → 409 UNKNOWN, never 404 ──────

def _fail_delegate_after_commit(monkeypatch, delegate_name) -> dict:
    """services.commands.<delegate_name> runs the REAL delegate (the money
    write COMMITS) and then raises ONCE — the probed commit-then-raise window
    (5E-0b / backlog #43 precedent) — then behaves for any later call."""
    real = getattr(cmd, delegate_name)
    state = {"calls": 0}

    def flaky_delegate(*args, **kwargs):
        result = real(*args, **kwargs)     # the write COMMITS here
        state["calls"] += 1
        if state["calls"] == 1:
            raise RuntimeError("post-commit explosion")
        return result

    monkeypatch.setattr(cmd, delegate_name, flaky_delegate)
    return state


def _post_interest(client, asof=None, key=None):
    headers = {"X-CSRF-Token": "t"}
    if key is not None:
        headers["Idempotency-Key"] = key
    body = {} if asof is None else {"asof": asof}
    return client.post("/api/web/v1/plan/savings/interest/post",
                       headers=headers, json=body)


def test_open_term_post_commit_failure_keeps_claim_409_unknown(monkeypatch):
    db.init_db()
    user_id = _user("pc-open")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            _fail_delegate_after_commit(monkeypatch, "open_term_from_goal")
            with pytest.raises(RuntimeError):
                _open_term(client, amount=100.0, key="pc-open-1")
            assert len(_accounts(user_id)) == 1       # opened exactly once
            retry = _open_term(client, amount=100.0, key="pc-open-1")
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert len(_accounts(user_id)) == 1           # never a second account
        assert len(_rows(user_id)) == 2               # create + ONE debit
    finally:
        db.delete_user_account(user_id)


def test_settle_post_commit_failure_keeps_claim_409_unknown(monkeypatch):
    db.init_db()
    user_id = _user("pc-settle")
    start, maturity = date(2025, 1, 1), date(2026, 1, 1)
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=500.0).status_code == 200
            account_id = _open_term(client, amount=200.0, annual_rate_pct=4.0,
                                    start=start.isoformat(),
                                    maturity=maturity.isoformat()
                                    ).json()["affected_ids"][0]
            _fail_delegate_after_commit(monkeypatch, "settle_term_account")
            with pytest.raises(RuntimeError):
                _term_post(client, account_id, "settle", key="pc-settle-1")
            assert _accounts(user_id).iloc[0]["status"] == "closed"
            retry = _term_post(client, account_id, "settle", key="pc-settle-1")
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        frame = _rows(user_id)
        assert len(frame[frame["settlement_ref"].fillna("")
                         .str.startswith(f"term-settle:{account_id}")]) == 2
        interest = db.get_income(user_id)
        assert len(interest[interest["source"] == "Term interest"]) == 1
    finally:
        db.delete_user_account(user_id)


def test_archive_term_post_commit_failure_keeps_claim_409_unknown(monkeypatch):
    db.init_db()
    user_id = _user("pc-archive")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            account_id = _open_term(client, amount=100.0
                                    ).json()["affected_ids"][0]
            assert _term_post(client, account_id, "settle").status_code == 200
            _fail_delegate_after_commit(monkeypatch,
                                        "soft_delete_account_checked")
            with pytest.raises(RuntimeError):
                _term_post(client, account_id, "archive", key="pc-arch-1")
            assert bool(_accounts(user_id, include_deleted=True)
                        .iloc[0]["is_deleted"])
            retry = _term_post(client, account_id, "archive",
                               key="pc-arch-1")
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert len(_accounts(user_id, include_deleted=True)) == 1
    finally:
        db.delete_user_account(user_id)


def test_restore_term_post_commit_failure_keeps_claim_409_unknown(monkeypatch):
    db.init_db()
    user_id = _user("pc-restore")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            account_id = _open_term(client, amount=100.0
                                    ).json()["affected_ids"][0]
            assert _term_post(client, account_id, "settle").status_code == 200
            assert _term_post(client, account_id, "archive").status_code == 200
            _fail_delegate_after_commit(
                monkeypatch, "restore_savings_account_checked")
            with pytest.raises(RuntimeError):
                _term_post(client, account_id, "restore", key="pc-res-1")
            assert not bool(_accounts(user_id)
                            .iloc[0]["is_deleted"])    # restored exactly once
            retry = _term_post(client, account_id, "restore",
                               key="pc-res-1")
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert len(_accounts(user_id, include_deleted=True)) == 1
    finally:
        db.delete_user_account(user_id)


def test_interest_post_commit_failure_keeps_claim_409_unknown(monkeypatch):
    db.init_db()
    user_id = _user("pc-interest")
    try:
        _income(user_id, 1000.0)
        _seed_365_goal(user_id)
        with _client(user_id) as client:
            _fail_delegate_after_commit(monkeypatch, "post_monthly_interest")
            with pytest.raises(RuntimeError):
                _post_interest(client, asof="2025-01-31", key="pc-int-1")
            credits = _rows(user_id)[lambda f: f["accrual_key"].notna()]
            assert len(credits) == 1                  # posted exactly once
            retry = _post_interest(client, asof="2025-01-31",
                                   key="pc-int-1")
        assert retry.status_code == 409, retry.json()
        assert retry.json()["detail"]["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        credits = _rows(user_id)[lambda f: f["accrual_key"].notna()]
        assert len(credits) == 1                      # never a second posting
    finally:
        db.delete_user_account(user_id)


# ── Transport validation ──────────────────────────────────────────────────────

def test_terms_bodies_reject_unknown_fields_and_bad_values():
    db.init_db()
    user_id = _user("pydantic")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            sneaky = client.post(
                "/api/web/v1/plan/savings/terms",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Car", "name": "CD", "amount": 5.0,
                      "annual_rate_pct": 3.0, "start_date": "2026-01-01",
                      "maturity_date": "2027-01-01", "sneaky": 1})
            zero = client.post(
                "/api/web/v1/plan/savings/terms",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Car", "name": "CD", "amount": 0,
                      "annual_rate_pct": 3.0, "start_date": "2026-01-01",
                      "maturity_date": "2027-01-01"})
            raw = client.post(
                "/api/web/v1/plan/savings/terms",
                headers={"X-CSRF-Token": "t",
                         "Content-Type": "application/json"},
                content=b'{"goal_name": "Car", "name": "CD", "amount": NaN, '
                        b'"annual_rate_pct": 3.0, "start_date": "2026-01-01",'
                        b' "maturity_date": "2027-01-01"}')
            missing_dates = client.post(
                "/api/web/v1/plan/savings/terms",
                headers={"X-CSRF-Token": "t"},
                json={"goal_name": "Car", "name": "CD", "amount": 5.0,
                      "annual_rate_pct": 3.0})
            settle_extra = _term_post(client, "x" * 36, "settle",
                                      body={"nope": 1})
            interest_extra = client.post(
                "/api/web/v1/plan/savings/interest/post",
                headers={"X-CSRF-Token": "t"}, json={"nope": 1})
            interest_bad_date = client.post(
                "/api/web/v1/plan/savings/interest/post",
                headers={"X-CSRF-Token": "t"},
                json={"asof": "not-a-date"})
        for response in (sneaky, zero, raw, missing_dates, settle_extra,
                         interest_extra, interest_bad_date):
            assert response.status_code == 422, response.json()
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert _accounts(user_id).empty
        assert len(_rows(user_id)) == 1
        incomes = db.get_income(user_id)
        assert incomes[incomes["source"].isin(
            ("Savings interest", "Term interest"))].empty
    finally:
        db.delete_user_account(user_id)


def test_open_term_notes_capped_at_500_chars():
    """PIN (backlog #46): the term body's notes accept 500 chars; 501 are a
    422 VALIDATION_ERROR with loc pointing at notes — no term account is
    opened and no debit row is written for the rejected body."""
    db.init_db()
    user_id = _user("term-notes")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
            ok = _open_term(client, name="CD-500", notes="n" * 500)
            over = _open_term(client, name="CD-501", notes="n" * 501)
        assert ok.status_code == 200, ok.json()
        assert over.status_code == 422, over.json()
        assert over.json()["error"]["code"] == "VALIDATION_ERROR"
        locs = [tuple(err["loc"]) for err in over.json()["error"]["details"]]
        assert ("body", "notes") in locs, over.json()
        accounts = _accounts(user_id)
        assert len(accounts) == 1                    # only the capped open
        assert accounts.iloc[0]["notes"] == "n" * 500
        assert len(_rows(user_id)) == 2              # create + ONE debit
    finally:
        db.delete_user_account(user_id)
def test_crash_window_claim_reports_unknown_outcome():
    """A result-less claim from a crashed attempt replays as 409 UNKNOWN —
    the pre-validation lookup finds the claim before any payload validation."""
    db.init_db()
    user_id = _user("crash")
    try:
        _income(user_id, 1000.0)
        with _client(user_id) as client:
            assert _goal(client, deposit=400.0).status_code == 200
        from services import savings_commands as sc
        payload = {"goal_name": "Car", "name": "CD-12", "amount": 100.0,
                   "currency": "EUR", "annual_rate_pct": 3.0,
                   "start_date": "2026-01-01",
                   "maturity_date": "2027-01-01", "notes": ""}
        with db.get_session() as session:
            db._claim_idempotency(
                session, user_id, sc.TERM_OPEN_OPERATION, "term-crash-1",
                sc.request_hash(payload))
        with _client(user_id) as client:
            response = _open_term(client, amount=100.0, key="term-crash-1")
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert "NEW key" in detail["message"]
        assert _accounts(user_id).empty               # never executed
    finally:
        db.delete_user_account(user_id)
