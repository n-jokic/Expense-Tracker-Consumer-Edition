"""NJO-12: income logging and auto-allocation for the desktop client.

The reference for totals is the legacy page itself: the parity tests drive
app_pages/log_income.py with AppTest and compare its rows and balances with
those of the desktop API on an identical account.
"""

import calendar
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

import db
import notifications
import queries as q
import services.commands as commands
from api import app as sync_app
from auth import hash_password
from domain.errors import http_error, validation_error
from server.desktop.income import register_income_routes
from services.finance_queries import get_savings_summary, unallocated_funds_eur

BASE = "/api/web/v1/income"
TODAY = date.today()
ROOT = Path(__file__).resolve().parents[1]


def _make_user(name: str) -> int:
    db.init_db()
    if db.username_exists(name):
        db.delete_user_account(db.get_user_by_username(name)["id"])
    return db.create_user(name, f"{name}@example.test",
                          hash_password("test1234"), name)


@pytest.fixture()
def user():
    uid = _make_user("desktop_income")
    yield uid
    db.delete_user_account(uid)


@pytest.fixture()
def legacy_user():
    uid = _make_user("legacy_income")
    yield uid
    db.delete_user_account(uid)


def _client(user_id: int) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error)
    app.add_exception_handler(HTTPException, http_error)

    def current_user() -> dict:
        return {"user_id": user_id}

    def require_csrf(request: Request, who: dict = Depends(current_user)) -> dict:
        if not request.headers.get("X-CSRF-Token"):
            raise HTTPException(status_code=403, detail={
                "code": "CSRF_INVALID", "message": "CSRF token is missing"})
        return who

    register_income_routes(app, current_user, require_csrf)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture()
def client(user):
    with _client(user) as c:
        yield c


def _headers(key=None, revision=None) -> dict:
    return {"X-CSRF-Token": "t",
            **({"Idempotency-Key": key} if key else {}),
            **({"If-Match": revision} if revision else {})}


def _log(client, key=None, **body):
    return client.post(f"{BASE}/entries", json=body, headers=_headers(key))


def _code(response) -> str:
    return response.json()["error"]["code"]


def _seed(uid: int) -> str:
    """Opening cash, one goal with a rate and one loan; returns the loan id."""
    db.save_settings(uid, {"currency_rates": {"USD": 1.25}})
    db.add_income(uid, {
        "date": date(2025, 1, 1), "source": "Other", "income_type": "Other",
        "budgeted": 1000.0, "budgeted_eur": 1000.0, "actual": 1000.0,
        "actual_eur": 1000.0, "currency": "EUR", "notes": "opening"})
    commands.deposit_to_goal(uid, "Holiday", 200.0, entry_date=date(2025, 1, 1),
                             target_eur=3000.0, interest_rate=3.65)
    return db.add_loan(uid, {
        "name": "Car", "principal": 5000.0, "currency": "EUR",
        "principal_eur": 5000.0, "annual_rate": 5.0,
        "start_date": date(2025, 1, 1), "term_months": 60, "payment_day": 1,
        "status": "active", "notes": ""})


def _rules(uid: int, loan_id: str, goal_pct=20.0, loan_pct=10.0) -> None:
    db.save_settings(uid, {"auto_alloc_rules": {"enabled": True, "targets": [
        {"type": "goal", "ref": "Holiday", "pct": goal_pct},
        {"type": "loan", "ref": loan_id, "pct": loan_pct}]}})


def _state(uid: int) -> dict:
    """Everything that must agree: cash, income, savings, loan payments, audit."""
    income = db.get_income(uid)
    savings = db.get_savings(uid)
    expenses = db.get_expenses(uid)
    audit = db.get_audit_log(uid, limit=500)
    money = ["income_type", "source", "budgeted", "actual", "currency",
             "budgeted_eur", "actual_eur", "hours", "rate"]
    return {
        "cash": unallocated_funds_eur(uid),
        "income": sorted(map(str, income[money].fillna(0).values.tolist())),
        "savings": sorted(savings["deposited_eur"].tolist()),
        "goals": get_savings_summary(uid)["goals"],
        "expenses": sorted(expenses["amount_eur"].tolist()) if len(expenses) else [],
        "audit": sorted((action, table) for action, table
                        in zip(audit["action"], audit["table_name"])
                        if table in ("income", "savings", "expenses", "loans")),
    }


# ── Parity with the legacy page ───────────────────────────────────────────────

def _legacy_page(uid: int) -> AppTest:
    # The page would otherwise fetch live rates and replace the seeded one.
    db.save_settings(uid, {"rates_updated_at": datetime.now(timezone.utc)})
    for name in ("_income", "_savings", "_loans", "_income_templates"):
        getattr(q, name).clear()
    db.bump_data_revision(uid)
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    for key, value in {"authenticated": True, "user_id": uid,
                       "username": "legacy_income", "display_name": "Legacy",
                       "household_id": None, "onboarding_complete": True,
                       "onboarding_step": 0}.items():
        at.session_state[key] = value
    at.run()
    at.switch_page(str(ROOT / "app_pages" / "log_income.py"))
    at.run()
    assert not at.exception
    return at


def _field(elements, label: str):
    return next(e for e in elements if e.label.startswith(label))


@pytest.mark.parametrize("allocation", [False, True])
@pytest.mark.parametrize("kind, currency", [
    ("Bonus / Raise", "EUR"), ("Freelance", "USD"), ("Hourly", "EUR"),
    ("Salary", "EUR")])
def test_totals_match_the_legacy_page(user, legacy_user, kind, currency, allocation):
    for uid in (user, legacy_user):
        loan_id = _seed(uid)
        if allocation:
            _rules(uid, loan_id)

    at = _legacy_page(legacy_user)
    at.selectbox(key="inc_type").set_value(kind)
    at.selectbox(key="inc_cur").set_value(currency)
    at.run()
    body = {"income_type": kind, "currency": currency}
    if kind == "Hourly":
        _field(at.number_input, "Hours worked").set_value(37.5)
        _field(at.number_input, "Hourly rate").set_value(21.33)
        body |= {"hours": 37.5, "rate": 21.33}
    else:
        _field(at.number_input, "Actual (").set_value(1234.56)
        body["amount"] = 1234.56
        if kind == "Freelance":
            _field(at.number_input, "Budgeted (").set_value(1000.0)
            body["budgeted"] = 1000.0
    _field(at.button, "Save income").click()
    at.run()
    assert not at.exception

    with _client(user) as client:
        response = _log(client, **body)
    assert response.status_code == 200, response.text
    assert (response.json()["allocation"] is not None) == allocation
    assert _state(user) == _state(legacy_user)


def test_fixed_salary_matches_the_legacy_page(user, legacy_user):
    for uid in (user, legacy_user):
        db.save_settings(uid, {"salary_amount": 2500.0, "salary_currency": "USD",
                               "salary_day": 31, "salary_active": True,
                               "currency_rates": {"USD": 1.25}})
        db.sync_salary_income_template(uid)
    at = _legacy_page(legacy_user)
    at.selectbox(key="inc_type").set_value("Salary")
    at.run()
    _field(at.button, "Save income").click()
    at.run()
    assert not at.exception
    with _client(user) as client:
        assert _log(client, income_type="Salary",
                    use_fixed_salary=True).status_code == 200
    assert _state(user) == _state(legacy_user)
    last = calendar.monthrange(TODAY.year, TODAY.month)[1]
    for uid in (user, legacy_user):
        assert db.get_income(uid).iloc[0]["date"].date() == TODAY.replace(day=last)


# ── Conservation and allocation failures ──────────────────────────────────────

def test_allocation_conserves_money(client, user):
    loan_id = _seed(user)
    _rules(user, loan_id)
    before = _state(user)
    result = _log(client, income_type="Freelance", amount=1000.0).json()
    after = _state(user)
    applied = {a["type"]: a["amount_eur"] for a in result["allocation"]["applied"]}
    assert applied == {"goal": 200.0, "loan": 100.0}
    assert round(after["cash"] - before["cash"], 2) == 700.0
    assert after["goals"][0] == before["goals"][0] | {"balance_eur": 400.0}
    assert after["expenses"] == [100.0]


def test_tight_pool_scales_and_never_overdraws(client, user):
    loan_id = _seed(user)  # leaves 5800: 1000 income + 5000 loan - 200 saved
    _rules(user, loan_id, goal_pct=50, loan_pct=50)
    db.add_expense(user, {"date": TODAY, "category": "Other", "description": "x",
                          "amount": 6700.0, "currency": "EUR",
                          "amount_eur": 6700.0, "recurring": False, "notes": ""})
    result = _log(client, income_type="Freelance", amount=1000.0).json()
    assert result["allocation"]["scaled"] is True
    assert sum(a["amount_eur"] for a in result["allocation"]["applied"]) == 100.0
    assert unallocated_funds_eur(user) == 0.0


def test_failed_target_moves_nothing_and_is_reported(client, user):
    _seed(user)
    _rules(user, "gone")
    before = unallocated_funds_eur(user)
    result = _log(client, income_type="Freelance", amount=1000.0).json()
    assert [e["ref"] for e in result["allocation"]["errors"]] == ["gone"]
    assert round(unallocated_funds_eur(user) - before, 2) == 800.0
    assert _state(user)["expenses"] == []


@pytest.mark.parametrize("body", [
    {"amount": 0}, {"amount": -5}, {}, {"amount": 10, "currency": "XXX"},
    {"amount": 10, "income_type": "Lottery"}, {"amount": 2_000_000},
    {"income_type": "Hourly", "hours": 10}, {"income_type": "Hourly", "rate": 10},
    {"income_type": "Salary", "use_fixed_salary": True},
    {"income_type": "Hourly", "hours": 700, "rate": 900_000}])
def test_invalid_income_changes_nothing(client, user, body):
    loan_id = _seed(user)
    _rules(user, loan_id)
    before = _state(user)
    assert _log(client, **body).status_code == 422
    assert _state(user) == before


# ── Retries ───────────────────────────────────────────────────────────────────

def test_same_key_replays_the_result_and_posts_once(client, user):
    _rules(user, _seed(user))
    body = {"income_type": "Freelance", "amount": 1000.0}
    first = _log(client, "key-1", **body)
    state = _state(user)
    again = _log(client, "key-1", **body)
    assert first.status_code == again.status_code == 200
    assert again.json() == first.json()
    assert _state(user) == state
    changed = _log(client, "key-1", **(body | {"amount": 5.0}))
    assert (changed.status_code, _code(changed)) == (409, "IDEMPOTENCY_KEY_REUSED")
    assert _state(user) == state


def test_same_entry_with_a_new_key_is_a_duplicate(client, user):
    _rules(user, _seed(user))
    body = {"income_type": "Freelance", "amount": 1000.0}
    assert _log(client, "key-1", **body).status_code == 200
    state = _state(user)
    again = _log(client, "key-2", **body)
    assert (again.status_code, _code(again)) == (409, "INCOME_DUPLICATE")
    assert _state(user) == state


def test_crash_between_income_and_allocation_never_posts_twice(
        client, user, monkeypatch):
    _rules(user, _seed(user))
    body = {"income_type": "Freelance", "amount": 1000.0}
    with monkeypatch.context() as patch:
        def crash(*_args, **_kwargs):
            raise RuntimeError("stopped")
        patch.setattr(commands, "apply_auto_allocations", crash)
        assert _log(client, "key-1", **body).status_code == 500
    state = _state(user)
    assert len(state["income"]) == 2  # the opening entry and this one
    same_key = _log(client, "key-1", **body)
    assert (same_key.status_code, _code(same_key)) \
        == (409, "IDEMPOTENCY_UNKNOWN_OUTCOME")
    assert _code(_log(client, "key-2", **body)) == "INCOME_DUPLICATE"
    assert _state(user) == state


def test_failure_inside_the_income_write_leaves_nothing(client, user, monkeypatch):
    _rules(user, _seed(user))
    before = _state(user)
    with monkeypatch.context() as patch:
        def crash(*_args, **_kwargs):
            raise RuntimeError("stopped")
        patch.setattr(db, "add_income", crash)
        assert _log(client, "key-1", income_type="Freelance",
                    amount=1000.0).status_code == 500
    assert _state(user) == before
    assert _log(client, "key-1", income_type="Freelance",
                amount=1000.0).status_code == 200


# ── Periods, edit, delete, restore ────────────────────────────────────────────

def test_period_reads_one_month(client, user):
    last_month = TODAY.replace(day=1) - timedelta(days=1)
    _log(client, income_type="Freelance", amount=100.0, date=str(last_month))
    _log(client, income_type="Freelance", amount=40.0, date=str(TODAY))
    current = client.get(BASE).json()
    assert [e["actual_eur"] for e in current["entries"]] == [40.0]
    assert current["total_eur"] == 40.0
    assert current["unallocated_eur"] == 140.0
    earlier = client.get(BASE, params={"period": f"{last_month:%Y-%m}"}).json()
    assert [e["date"] for e in earlier["entries"]] == [str(last_month)]
    bad = client.get(BASE, params={"period": "2026-13"})
    assert (bad.status_code, _code(bad)) == (422, "PERIOD_INVALID")


def test_edit_delete_restore_with_revision(client, user):
    income_id = _log(client, income_type="Freelance",
                     amount=100.0).json()["affected_ids"][0]
    entry = client.get(BASE).json()["entries"][0]
    url = f"{BASE}/entries/{income_id}"
    missing = client.patch(url, json={"actual": 90}, headers=_headers())
    assert (missing.status_code, _code(missing)) == (428, "INCOME_REVISION_REQUIRED")

    edited = client.patch(url, json={"actual": 150, "income_type": "Rental"},
                          headers=_headers("edit", entry["revision"]))
    assert edited.status_code == 200
    replay = client.patch(url, json={"actual": 150, "income_type": "Rental"},
                          headers=_headers("edit", entry["revision"]))
    assert replay.json() == edited.json()
    state = _state(user)
    assert state["cash"] == 150.0
    for stale in (
            client.patch(url, json={"actual": 1}, headers=_headers(revision=entry["revision"])),
            client.delete(url, headers=_headers(revision=entry["revision"]))):
        assert (stale.status_code, _code(stale)) == (409, "INCOME_REVISION_CONFLICT")
    assert _state(user) == state

    entry = client.get(BASE).json()["entries"][0]
    assert (entry["source"], entry["income_type"]) == ("Rental", "Rental")
    assert client.delete(url, headers=_headers(revision=entry["revision"])).status_code == 200
    assert unallocated_funds_eur(user) == 0.0
    deleted = client.get(BASE).json()["deleted"][0]
    assert client.post(f"{url}/restore",
                       headers=_headers(revision=deleted["revision"])).status_code == 200
    assert unallocated_funds_eur(user) == 150.0
    actions = db.get_audit_log(user)
    actions = actions[actions["table_name"] == "income"]["action"].tolist()
    assert actions == ["RESTORE", "DELETE", "UPDATE", "CREATE"]


def test_note_edit_keeps_the_historical_rate(client, user):
    db.save_settings(user, {"currency_rates": {"USD": 1.25}})
    _log(client, income_type="Freelance", amount=100.0, currency="USD")
    db.save_settings(user, {"currency_rates": {"USD": 2.0}})
    entry = client.get(BASE).json()["entries"][0]
    client.patch(f"{BASE}/entries/{entry['id']}", json={"notes": "May"},
                 headers=_headers(revision=entry["revision"]))
    entry = client.get(BASE).json()["entries"][0]
    assert (entry["notes"], entry["actual_eur"]) == ("May", 80.0)
    client.patch(f"{BASE}/entries/{entry['id']}", json={"actual": 120},
                 headers=_headers(revision=entry["revision"]))
    assert client.get(BASE).json()["entries"][0]["actual_eur"] == 60.0


def test_entries_of_other_flows_and_users_are_protected(client, user, legacy_user):
    row = {"date": TODAY, "source": "Term interest", "income_type": "Investment",
           "budgeted": 5.0, "budgeted_eur": 5.0, "actual": 5.0, "actual_eur": 5.0,
           "currency": "EUR"}
    db.add_income(user, row | {"settlement_ref": "term-settle:abc"})
    entry = client.get(BASE).json()["entries"][0]
    assert entry["read_only"] is True
    refused = client.delete(f"{BASE}/entries/{entry['id']}",
                            headers=_headers(revision=entry["revision"]))
    assert refused.status_code == 422
    foreign = db.add_income(legacy_user, row)
    assert client.delete(f"{BASE}/entries/{foreign}",
                         headers=_headers(revision="x")).status_code == 404
    assert unallocated_funds_eur(user) == unallocated_funds_eur(legacy_user) == 5.0


# ── Fixed salary, raises and cards ────────────────────────────────────────────

def test_salary_raise_and_card(client, user):
    salary = client.get(f"{BASE}/setup").json()["salary"]
    body = {"amount": 2000.0, "currency": "EUR", "day": 15, "active": True}
    assert client.patch(f"{BASE}/salary", json=body,
                        headers=_headers()).status_code == 428
    assert client.patch(f"{BASE}/salary", json=body,
                        headers=_headers(revision=salary["revision"])).status_code == 200
    assert _code(client.patch(f"{BASE}/salary", json=body, headers=_headers(
        revision=salary["revision"]))) == "INCOME_REVISION_CONFLICT"
    setup = client.get(f"{BASE}/setup").json()
    assert [(c["description"], c["amount"], c["from_salary"])
            for c in setup["cards"]] == [("Fixed salary", 2000.0, True)]
    card = setup["cards"][0]
    assert client.delete(f"{BASE}/cards/{card['id']}", headers=_headers(
        revision=card["revision"])).status_code == 422

    raise_body = {"amount": 1900.0, "currency": "EUR", "effective_date": str(TODAY)}
    refused = client.post(f"{BASE}/raises", json=raise_body,
                          headers=_headers(revision=setup["salary"]["revision"]))
    assert refused.status_code == 422
    # A logged salary above the stored one records the raise in the same step.
    logged = _log(client, income_type="Salary", amount=2200.0, record_raise=True)
    assert logged.json()["message"] == "Income saved and raise recorded."
    setup = client.get(f"{BASE}/setup").json()
    assert setup["salary"]["amount"] == setup["cards"][0]["amount"] == 2200.0
    assert [r["amount"] for r in setup["raises"]] == [2200.0]
    raised = client.post(f"{BASE}/raises", json=raise_body | {"amount": 2300.0},
                         headers=_headers(revision=setup["salary"]["revision"]))
    assert raised.status_code == 200
    assert client.get(f"{BASE}/setup").json()["salary"]["amount"] == 2300.0


def test_card_logs_once_per_month(client, user):
    created = client.post(f"{BASE}/cards", headers=_headers("card"), json={
        "description": "Flat rent", "income_type": "Rental", "amount": 450.0,
        "due_day": 31})
    card_id = created.json()["affected_ids"][0]

    def shown():
        card = client.get(f"{BASE}/setup").json()["cards"][0]
        legacy = notifications._unlogged_income_templates(
            db.get_income_templates(user), db.get_income(user), TODAY)
        assert card["logged_this_month"] == (len(legacy) == 0)
        return card

    assert shown()["logged_this_month"] is False
    assert _log(client, card_id=card_id).status_code == 200
    assert shown()["logged_this_month"] is True
    entry = client.get(BASE).json()["entries"][0]
    assert (entry["source"], entry["actual"], entry["read_only"]) \
        == ("Flat rent", 450.0, False)
    assert _code(_log(client, card_id=card_id, amount=1.0)) == "INCOME_CARD_LOGGED"

    client.delete(f"{BASE}/entries/{entry['id']}",
                  headers=_headers(revision=entry["revision"]))
    again = _log(client, card_id=card_id)
    assert _code(again) == "INCOME_CARD_LOGGED"
    assert "Restore" in again.json()["error"]["message"]
    next_month = (TODAY.replace(day=28) + timedelta(days=4)).replace(day=1)
    assert _log(client, card_id=card_id, date=str(next_month)).status_code == 200

    card = shown()
    body = {"description": "Flat rent", "income_type": "Rental", "amount": 500.0}
    url = f"{BASE}/cards/{card_id}"
    assert client.patch(url, json=body, headers=_headers()).status_code == 428
    assert client.patch(url, json=body, headers=_headers(
        revision=card["revision"])).status_code == 200
    assert _code(client.delete(url, headers=_headers(
        revision=card["revision"]))) == "INCOME_REVISION_CONFLICT"
    assert client.delete(url, headers=_headers(
        revision=shown()["revision"])).status_code == 200
    assert client.get(f"{BASE}/setup").json()["cards"] == []


# ── Allocation rules ──────────────────────────────────────────────────────────

def test_allocation_rules_save_and_reject(client, user):
    loan_id = _seed(user)
    url = f"{BASE}/allocation"
    revision = client.get(f"{BASE}/setup").json()["allocation"]["revision"]
    good = [{"type": "goal", "ref": "Holiday", "pct": 20},
            {"type": "loan", "ref": loan_id, "pct": 10}]
    before = _state(user)
    for bad in ([{"type": "goal", "ref": "Nope", "pct": 20}],
                [{"type": "loan", "ref": "nope", "pct": 20}],
                [{"type": "stock", "ref": "x", "pct": 20}],
                [{"type": "goal", "ref": "Holiday", "pct": 0}],
                [{"type": "goal", "ref": "Holiday", "pct": 101}],
                [{"type": "goal", "ref": "Holiday", "pct": -5}]):
        assert client.patch(url, json={"enabled": True, "targets": bad},
                            headers=_headers(revision=revision)).status_code == 422
    assert _state(user) == before
    body = {"enabled": True, "targets": good}
    assert client.patch(url, json=body, headers=_headers()).status_code == 428
    assert client.patch(url, json=body,
                        headers=_headers(revision=revision)).status_code == 200
    stale = client.patch(url, json={"enabled": False, "targets": []},
                         headers=_headers(revision=revision))
    assert _code(stale) == "INCOME_REVISION_CONFLICT"
    saved = client.get(f"{BASE}/setup").json()["allocation"]
    assert (saved["enabled"], saved["targets"]) == (True, good)
    assert db.get_settings(user)["auto_alloc_rules"] == body
    # The rules can be switched off even when a target is gone.
    off = client.patch(url, json={"enabled": False, "targets": [
        {"type": "goal", "ref": "Gone", "pct": 5}]},
        headers=_headers(revision=saved["revision"]))
    assert off.status_code == 200


def test_mutations_need_csrf(client):
    assert client.post(f"{BASE}/entries", json={"amount": 5}).status_code == 403


# ── Phone sync ────────────────────────────────────────────────────────────────

class Phone:
    """A paired phone that keeps the rows it received, over the real sync API."""

    def __init__(self, uid: int):
        _device, code = db.create_pairing_device(uid)
        self.http = TestClient(sync_app)
        self.headers = {"Authorization": f"Bearer {db.complete_pairing(code, 'P')}"}
        self.cursor, self.rows = "1970-01-01T00:00:00", {}

    def sync(self, *changes) -> dict:
        body = self.http.post("/api/v2/sync", headers=self.headers, json={
            "since": self.cursor, "schema_version": 4, "snapshot_page": 0,
            "changes": [{"base": self.cursor, "table": "income", **c}
                        for c in changes]}).json()
        assert not body["snapshot"].get("has_more")
        self.cursor = body["cursor"]
        for table in ("income", "savings", "expenses"):
            for row in body["snapshot"][table]:
                self.rows[table, row["id"]] = row
        return body

    def total(self, table: str, column: str) -> float:
        return round(sum(row[column] for (name, _), row in self.rows.items()
                         if name == table and not row["is_deleted"]), 2)


def _assert_same_totals(phone: Phone, uid: int) -> None:
    for table, frame, column in (
            ("income", db.get_income(uid), "actual_eur"),
            ("savings", db.get_savings(uid), "deposited_eur"),
            ("expenses", db.get_expenses(uid), "amount_eur")):
        expected = round(frame[column].sum(), 2) if len(frame) else 0.0
        assert phone.total(table, column) == expected, table


def test_phone_follows_every_desktop_income_change(client, user):
    loan_id = _seed(user)
    _rules(user, loan_id)
    phone = Phone(user)
    phone.sync()
    _assert_same_totals(phone, user)

    income_id = _log(client, income_type="Freelance", amount=1000.0,
                     currency="USD").json()["affected_ids"][0]
    phone.sync()
    _assert_same_totals(phone, user)
    assert phone.rows["income", income_id]["actual_eur"] == 800.0
    assert phone.total("savings", "deposited_eur") == 360.0  # 200 + 20 % of 800
    assert phone.total("expenses", "amount_eur") == 80.0

    url = f"{BASE}/entries/{income_id}"

    def entry(group="entries"):
        return next(e for e in client.get(BASE).json()[group] if e["id"] == income_id)

    client.patch(url, json={"actual": 500}, headers=_headers(revision=entry()["revision"]))
    phone.sync()
    _assert_same_totals(phone, user)
    client.delete(url, headers=_headers(revision=entry()["revision"]))
    phone.sync()
    _assert_same_totals(phone, user)
    assert phone.rows["income", income_id]["is_deleted"] is True
    client.post(f"{url}/restore", headers=_headers(revision=entry("deleted")["revision"]))
    phone.sync()
    _assert_same_totals(phone, user)
    assert phone.rows["income", income_id]["is_deleted"] is False


def test_phone_edit_keeps_card_and_reaches_the_desktop(client, user):
    card_id = client.post(f"{BASE}/cards", headers=_headers("card"), json={
        "description": "Flat rent", "income_type": "Rental",
        "amount": 450.0}).json()["affected_ids"][0]
    income_id = _log(client, card_id=card_id).json()["affected_ids"][0]
    phone = Phone(user)
    phone.sync()
    before = client.get(BASE).json()["entries"][0]

    # The phone sends only the changed fields, with EUR for a changed amount.
    result = phone.sync({"id": income_id, "fields": {
        "actual": 400.0, "actual_eur": 400.0, "currency": "EUR"}})
    assert (result["applied"], result["failed"]) == (
        [{"id": income_id, "table": "income", "status": "updated"}], [])
    entry = client.get(BASE).json()["entries"][0]
    assert (entry["actual"], entry["income_type"], entry["source"]) \
        == (400.0, "Rental", "Flat rent")
    assert unallocated_funds_eur(user) == 400.0
    assert client.get(f"{BASE}/setup").json()["cards"][0]["logged_this_month"] is True
    assert _code(_log(client, card_id=card_id)) == "INCOME_CARD_LOGGED"
    stale = client.patch(f"{BASE}/entries/{income_id}", json={"actual": 1},
                         headers=_headers(revision=before["revision"]))
    assert _code(stale) == "INCOME_REVISION_CONFLICT"
    audit = db.get_audit_log(user)
    audit = audit[audit["table_name"] == "income"]
    assert audit["action"].tolist() == ["UPDATE", "CREATE"]


def test_stale_phone_edit_is_a_conflict_and_changes_nothing(client, user):
    income_id = _log(client, income_type="Freelance",
                     amount=100.0).json()["affected_ids"][0]
    phone = Phone(user)
    phone.sync()
    entry = client.get(BASE).json()["entries"][0]
    client.patch(f"{BASE}/entries/{income_id}", json={"actual": 150},
                 headers=_headers(revision=entry["revision"]))
    state = _state(user)
    result = phone.sync({"id": income_id, "fields": {
        "actual": 90.0, "actual_eur": 90.0, "currency": "EUR"}})
    assert result["conflicts"] == [{"id": income_id, "table": "income"}]
    assert _state(user) == state


def test_income_created_or_deleted_on_the_phone_reaches_the_desktop(client, user):
    phone = Phone(user)
    phone.sync()
    fields = {"date": str(TODAY), "source": "Gift", "income_type": "Other",
              "actual": 50.0, "currency": "EUR", "actual_eur": 50.0,
              "is_deleted": False}
    for _ in range(2):  # the second push is a retry
        assert phone.sync({"id": "phone-1", "fields": fields})["failed"] == []
    entry = client.get(BASE).json()["entries"]
    assert [(e["source"], e["actual_eur"], e["read_only"]) for e in entry] \
        == [("Gift", 50.0, False)]
    phone.sync({"id": "phone-1", "fields": {
        "is_deleted": True, "deleted_at": f"{TODAY}T10:00:00.000Z"}})
    listing = client.get(BASE).json()
    assert (listing["entries"], len(listing["deleted"])) == ([], 1)
    assert unallocated_funds_eur(user) == 0.0
