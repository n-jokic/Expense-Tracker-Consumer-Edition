"""NJO-49 — account creation and first setup on the desktop."""

import pytest
from fastapi.testclient import TestClient

import auth
import db
from server.desktop.app import create_app
from server.desktop.sessions import DesktopSessionStore
from services.finance_queries import unallocated_funds_eur

API = "/api/web/v1"
NAME = "desktop_signup"
ACCOUNT = {"username": NAME, "email": f"{NAME}@example.test",
           "password": "test1234", "display_name": "New User"}
NAMES = (NAME, f"{NAME}_2")


def _remove_accounts():
    for name in NAMES:
        user = db.get_user_by_username(name)
        if user:
            db.delete_user_account(user["id"])


@pytest.fixture()
def client(monkeypatch):
    """A started desktop app without a session."""
    db.init_db()
    monkeypatch.delenv("ALLOW_REGISTRATION", raising=False)
    auth._attempts.clear()
    _remove_accounts()
    app = create_app(session_store=DesktopSessionStore(startup_secret="s"))
    with TestClient(app) as value:
        value.headers["Origin"] = "http://testserver"
        value.post(f"{API}/session/exchange", json={"secret": "s"})
        yield value
    _remove_accounts()
    auth._attempts.clear()


def _code(response):
    return response.status_code, response.json()["error"]["code"]


def _register(client, key=None, **changes):
    return client.post(f"{API}/session/register", json={**ACCOUNT, **changes},
                       headers={"Idempotency-Key": key} if key else {})


@pytest.fixture()
def signed_in(client):
    """A new account, signed in, with an unfinished setup."""
    assert _register(client).status_code == 200
    login = client.post(f"{API}/session/login", json={
        "username": NAME, "password": ACCOUNT["password"]})
    assert login.status_code == 200, login.text
    assert login.json()["setup_complete"] is False
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    client.user_id = login.json()["user"]["id"]
    return client


# ── Account creation ──────────────────────────────────────────────────────────

def test_a_new_account_is_normalised_and_needs_a_sign_in(client):
    response = _register(client, username=f" {NAME.upper()} ",
                         email=" Desktop_Signup@Example.test ", display_name=" ")
    assert (response.status_code, response.json()) == (200, {"created": True})
    user = db.get_user_by_username(NAME)
    assert (user["email"], user["display_name"]) == (f"{NAME}@example.test", NAME)
    assert auth.verify_password("test1234", user["password_hash"])
    session = client.get(f"{API}/session").json()
    assert (session["authenticated"], session["setup_complete"]) == (False, None)


@pytest.mark.parametrize("change, message", [
    ({"username": "ab"}, "Username must be at least 3 characters."),
    ({"username": "a b c"}, "Username can only contain letters, numbers, and underscores."),
    ({"email": "nope"}, "Please enter a valid email address."),
    ({"password": "short1"}, "Password must be at least 8 characters."),
    ({"password": "longenough"}, "Password must contain at least one number."),
    ({"password": "1" * 73}, "Password must be at most 72 bytes (bcrypt limit)."),
])
def test_invalid_values_are_rejected(client, change, message):
    response = _register(client, **change)
    assert _code(response) == (422, "MUTATION_REJECTED")
    assert response.json()["error"]["message"] == message
    assert not db.username_exists(NAME)


def test_a_taken_username_and_a_taken_email_give_the_same_answer(client, monkeypatch):
    assert _register(client).status_code == 200
    hashed = []
    real_hash = auth.hash_password
    monkeypatch.setattr(auth, "hash_password",
                        lambda plain: hashed.append(plain) or real_hash(plain))
    username = _register(client, email="other@example.test")
    email = _register(client, username=NAMES[1])
    assert _code(username) == (409, "ACCOUNT_NOT_CREATED")
    assert (username.status_code, username.json()) == (email.status_code, email.json())
    assert len(hashed) == 2  # both cost one bcrypt hash, as a success does
    assert not db.username_exists(NAMES[1])


def test_a_retry_creates_one_account(client):
    first = _register(client, key="k1")
    assert _register(client, key="k1").json() == first.json() == {"created": True}
    assert _code(_register(client, key="k1", password="other5678")) == (
        409, "IDEMPOTENCY_KEY_REUSED")
    assert _code(_register(client, key="k2")) == (409, "ACCOUNT_NOT_CREATED")
    assert auth.login_user(NAME, "test1234")[0]
    with db.get_session() as session:
        stored = [row.request_hash + str(row.response_json) for row in
                  session.query(db.MutationIdempotency).filter_by(
                      operation="account.register")]
    assert stored and "test1234" not in "".join(stored)


def test_an_invalid_key_creates_nothing(client):
    assert _code(_register(client, key="k" * 500)) == (400, "IDEMPOTENCY_KEY_INVALID")
    assert not db.username_exists(NAME)


def test_repeated_attempts_are_throttled(client):
    assert _register(client).status_code == 200
    for _ in range(auth.MAX_ATTEMPTS - 1):
        assert _code(_register(client)) == (409, "ACCOUNT_NOT_CREATED")
    assert _code(_register(client)) == (429, "TOO_MANY_ATTEMPTS")
    free = _register(client, username=NAMES[1], email="free@example.test")
    assert _code(free) == (429, "TOO_MANY_ATTEMPTS")
    assert not db.username_exists(NAMES[1])
    # Sign-in has its own limit.
    assert client.post(f"{API}/session/login", json={
        "username": NAME, "password": "test1234"}).status_code == 200


def test_registration_needs_the_startup_cookie_and_the_same_origin(client):
    client.headers["Origin"] = "http://evil.test"
    assert _code(_register(client)) == (403, "ORIGIN_INVALID")
    del client.headers["Origin"]
    assert _code(_register(client)) == (403, "ORIGIN_INVALID")
    client.headers["Origin"] = "http://testserver"
    client.cookies.clear()
    assert _code(_register(client)) == (401, "BOOTSTRAP_REQUIRED")
    assert not db.username_exists(NAME)


def test_registration_can_be_turned_off(client, monkeypatch):
    assert client.get(f"{API}/session").json()["registration_enabled"] is True
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    assert client.get(f"{API}/session").json()["registration_enabled"] is False
    assert _code(_register(client)) == (403, "REGISTRATION_DISABLED")
    assert not db.username_exists(NAME)


# ── First setup ───────────────────────────────────────────────────────────────

OPENING = {
    "as_of": "2026-08-23", "unallocated_cash_eur": 250,
    "savings_goals": [{"name": "Emergency", "liquid_balance_eur": 500}],
    "term_deposits": [{"goal_name": "Emergency", "name": "Six months",
                       "amount_eur": 200, "maturity_date": "2027-02-23"}],
    "loans": [{"name": "Car", "outstanding_eur": 1000, "remaining_months": 24}],
    "holdings": [{"symbol": "vwce.de", "quantity": 4, "cost_eur": 400}],
}


def _preferences(client, body, rev=None, key=None):
    rev = rev or client.get(f"{API}/setup/preferences").json()["revision"]
    headers = {"If-Match": rev, **({"Idempotency-Key": key} if key else {})}
    return client.post(f"{API}/setup/preferences", json=body, headers=headers)


def test_preferences_keep_the_other_rates(signed_in):
    db.save_settings(signed_in.user_id, {"currency_rates": {"USD": 1.2}})
    body = {"default_currency": "RSD", "rate": 117.5, "monthly_budget": 900}
    rev = signed_in.get(f"{API}/setup/preferences").json()["revision"]
    first = _preferences(signed_in, body, rev, "k1")
    assert first.status_code == 200, first.text
    assert _preferences(signed_in, body, rev, "k1").json() == first.json()
    stored = signed_in.get(f"{API}/setup/preferences").json()
    assert (stored["default_currency"], stored["monthly_budget"],
            stored["rates"]["RSD"]) == ("RSD", 900, 117.5)
    settings = db.get_settings(signed_in.user_id)
    assert settings["default_currency"] == "RSD"
    assert settings["monthly_budget"] == 900
    assert settings["currency_rates"] == {"USD": 1.2, "RSD": 117.5}
    assert _code(_preferences(signed_in, {**body, "monthly_budget": 1}, rev)) == (
        409, "SETUP_REVISION_CONFLICT")
    assert _code(signed_in.post(f"{API}/setup/preferences", json=body)) == (
        428, "SETUP_REVISION_REQUIRED")
    assert db.get_settings(signed_in.user_id)["monthly_budget"] == 900


@pytest.mark.parametrize("body, code", [
    ({"default_currency": "XXX", "rate": 1, "monthly_budget": 0}, "MUTATION_REJECTED"),
    ({"default_currency": "RSD", "monthly_budget": 0}, "MUTATION_REJECTED"),
    ({"default_currency": "RSD", "rate": 0, "monthly_budget": 0}, "VALIDATION_ERROR"),
    ({"default_currency": "EUR", "monthly_budget": -1}, "VALIDATION_ERROR"),
])
def test_invalid_preferences_save_nothing(signed_in, body, code):
    before = db.get_settings(signed_in.user_id)
    assert _code(_preferences(signed_in, body)) == (422, code)
    assert db.get_settings(signed_in.user_id) == before


def test_preview_writes_nothing_and_finish_runs_once(signed_in):
    preview = signed_in.post(f"{API}/setup/opening/preview", json=OPENING)
    assert preview.json() == {
        "existing_unallocated_eur": 0, "unallocated_cash_eur": 250,
        "resulting_unallocated_eur": 250, "opening_adjustment_eur": 350,
        "liquid_savings_eur": 500, "term_deposits_eur": 200,
        "loan_principal_eur": 1000, "holding_cost_eur": 400}
    assert db.get_income(signed_in.user_id).empty
    assert signed_in.get(f"{API}/session").json()["setup_complete"] is False

    before = db.get_data_revision(signed_in.user_id)
    headers = {"Idempotency-Key": "k1"}
    first = signed_in.post(f"{API}/setup/opening", json=OPENING, headers=headers)
    assert first.status_code == 200, first.text
    assert (first.json()["revision"] == before + 1
            == db.get_data_revision(signed_in.user_id))
    assert signed_in.post(f"{API}/setup/opening", json=OPENING,
                          headers=headers).json() == first.json()
    again = signed_in.post(f"{API}/setup/opening",
                           json={**OPENING, "unallocated_cash_eur": 9})
    assert _code(again) == (409, "SETUP_ALREADY_FINISHED")

    assert signed_in.get(f"{API}/session").json()["setup_complete"] is True
    assert unallocated_funds_eur(signed_in.user_id) == 250
    assert len(db.get_income(signed_in.user_id)) == 1
    assert len(db.get_savings_accounts(signed_in.user_id)) == 1
    assert len(db.get_loans(signed_in.user_id)) == 1
    assert db.get_holdings(signed_in.user_id).iloc[0]["symbol"] == "VWCE.DE"


def test_a_rejected_opening_names_the_row_and_can_be_corrected(signed_in):
    bad = {**OPENING, "loans": [{"name": "Car", "remaining_months": 24}]}
    for path in ("/setup/opening/preview", "/setup/opening"):
        response = signed_in.post(API + path, json=bad,
                                  headers={"Idempotency-Key": "k1"})
        assert _code(response) == (422, "MUTATION_REJECTED")
        assert response.json()["error"]["message"] == "Car balance must be a number."
    assert db.get_income(signed_in.user_id).empty
    assert signed_in.get(f"{API}/session").json()["setup_complete"] is False
    assert signed_in.post(f"{API}/setup/opening", json=OPENING,
                          headers={"Idempotency-Key": "k1"}).status_code == 200


@pytest.mark.parametrize("change, message", [
    ({"unallocated_cash_eur": 1e300}, "Unallocated cash exceeds the 10,000,000 EUR limit."),
    ({"holdings": [{"symbol": "X", "quantity": 1e-12}]},
     "X quantity must be within (0, 1000000000]."),
    ({"as_of": "2099-01-01"}, "As-of date must not be in the future."),
])
def test_extreme_values_are_rejected_with_a_reason(signed_in, change, message):
    for path in ("/setup/opening/preview", "/setup/opening"):
        response = signed_in.post(API + path, json={**OPENING, **change})
        assert _code(response) == (422, "MUTATION_REJECTED")
        assert response.json()["error"]["message"] == message
    assert db.get_income(signed_in.user_id).empty


def test_an_unfinished_setup_does_not_block_the_app(signed_in):
    assert signed_in.get(f"{API}/bootstrap").status_code == 200
    added = signed_in.post(f"{API}/settings/categories", json={"name": "Coffee"},
                           headers={"If-Match": signed_in.get(
                               f"{API}/settings/categories").json()["revision"]})
    assert added.status_code == 200, added.text


@pytest.mark.parametrize("path, body", [
    ("/setup/preferences", {"default_currency": "EUR", "monthly_budget": 5}),
    ("/setup/opening/preview", OPENING),
    ("/setup/opening", OPENING),
])
def test_setup_needs_a_session_and_the_csrf_token(signed_in, path, body):
    signed_in.headers["X-CSRF-Token"] = "wrong"
    assert _code(signed_in.post(API + path, json=body)) == (403, "CSRF_INVALID")
    signed_in.cookies.clear()
    assert _code(signed_in.post(API + path, json=body)) == (401, "UNAUTHENTICATED")
    assert db.get_income(signed_in.user_id).empty
