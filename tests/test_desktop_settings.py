"""Wave 5G-G3 — desktop Settings (minimal) backend.

Bare-app FastAPI tests mirroring tests/test_desktop_household.py: the route
module (server/desktop/settings.py) is registered on a stub app with a stub
principal and a stub CSRF dependency. Envelope codes are read from
response.json()["detail"]["code"]; pydantic rejections use the project
VALIDATION_ERROR envelope. Two users get their own clients where isolation
matters.

The surface is a STRICT ALLOWLIST by construction:

* GET /api/web/v1/settings serializes ONLY the keys of the response model
  (extra="forbid") — a deliberate superset of app.py's _BOOTSTRAP_KEYS safe
  entries plus this slice's fields (display name from the User row, the
  effective rate table, rates_updated_at). Secrets stored in the settings
  row (smtp_*, gh_token_enc, imap_app_password_enc, ai_api_key_enc,
  alert_email, gh_repo, imap_user) have NO field in the model and must never
  appear — pinned here with a user seeded through the REAL storage path
  (db.save_settings).
* PATCH /api/web/v1/settings accepts ONLY display_name / currency / rates
  (the legacy manual rate map); anything else (password, smtp, budgets,
  categories...) is rejected 422 via extra="forbid".
* POST /api/web/v1/settings/rates/refresh is the legacy "Refresh rates now"
  action: a FAILED fetch is 200 + changed=false + the exact legacy message
  (decision 7) — never a 5xx, never a wipe of the stored rates.

Mutations are CSRF-guarded, carry an OPTIONAL Idempotency-Key and delegate
to services/settings_commands.py (run_idempotent, DEFAULT
release_on_error=True, client-payload-only hashing). PATCH requires the
``revision`` of the last GET as If-Match (NJO-10).
"""

import json
import uuid

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

import db
import rates
from auth import hash_password
from domain.errors import validation_error as _validation_error

# The exact GET allowlist (pinned contract): every safe key that may appear —
# and therefore everything else must never appear.
ALLOWED_KEYS = {
    "display_name", "default_currency", "monthly_budget", "fun_money",
    "fun_categories", "travel_budget", "travel_categories", "salary_day",
    "bill_reminder_days", "agent_confirm_threshold_eur", "rates",
    "rates_updated_at", "default_rates", "revision",
}

# Secret-shaped storage keys (legacy settings sheet export denylist + the
# sync rules) — none of these may EVER appear on the wire.
SECRET_KEYS = (
    "smtp_password_enc", "smtp_user", "alert_email", "smtp_host", "smtp_port",
    "gh_token_enc", "gh_repo", "ai_api_key_enc", "imap_app_password_enc",
    "imap_user", "imap_host", "password", "token", "secret",
)

RATES_FAILURE_MESSAGE = ("Couldn't reach the rate service — keeping your "
                         "last known rates.")


def _user(suffix: str) -> int:
    username = f"settings_{suffix}"
    if db.username_exists(username):
        db.delete_user_account(db.get_user_by_username(username)["id"])
    return db.create_user(username, f"{username}@example.test",
                          hash_password("test1234"), f"User {suffix}")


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

    from server.desktop.settings import register_settings_routes
    register_settings_routes(app, web_current_user, require_csrf)
    return TestClient(app)


def _patch(client: TestClient, body: dict, key: str | None = None,
           revision: str | None = None):
    if revision is None:
        revision = client.get("/api/web/v1/settings").json()["revision"]
    headers = {"X-CSRF-Token": "t", "If-Match": revision}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.patch("/api/web/v1/settings", headers=headers, json=body)


def _refresh(client: TestClient, key: str | None = None):
    headers = {"X-CSRF-Token": "t"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post("/api/web/v1/settings/rates/refresh",
                       headers=headers, json={})


def _web_session_user(tmp_path):
    """Real-app session bootstrap (tests/test_desktop_api.py pattern) for the
    auth/CSRF pins: startup secret -> exchange -> login with a real user."""
    db.init_db()
    username = f"desktop_settings_{uuid.uuid4().hex[:10]}"
    user_id = db.create_user(username, f"{username}@example.test",
                             hash_password("password123"), "Settings User")
    from server.desktop.app import create_app
    from server.desktop.sessions import DesktopSessionStore
    store = DesktopSessionStore(startup_secret="desktop-test-secret")
    client = TestClient(create_app(session_store=store, assets_root=tmp_path))
    exchange = client.post("/api/web/v1/session/exchange",
                           json={"secret": "desktop-test-secret"})
    assert exchange.status_code == 200
    login = client.post("/api/web/v1/session/login",
                        json={"username": username, "password": "password123"},
                        headers={"Origin": "http://testserver"})
    assert login.status_code == 200
    return client, login.json()["csrf_token"], int(user_id)


# ── GET: the strict allowlist ─────────────────────────────────────────────────

def test_get_settings_allowlist_never_leaks_secrets():
    db.init_db()
    user = _user("view")
    try:
        # Seed secrets through the REAL storage path (the settings row holds
        # them column-per-key, exactly as the legacy page writes them).
        db.save_settings(user, {
            "smtp_password_enc": "enc-smtp-secret",
            "smtp_user": "smtp-login",
            "alert_email": "alerts@example.test",
            "smtp_host": "smtp.example.test",
            "gh_token_enc": "enc-gh-secret",
            "ai_api_key_enc": "enc-ai-secret",
            "imap_app_password_enc": "enc-imap-secret",
            "monthly_budget": 900.0,
        })
        with _client(user) as client:
            response = client.get("/api/web/v1/settings")
        assert response.status_code == 200
        body = response.json()
        assert set(body) == ALLOWED_KEYS
        for secret in SECRET_KEYS:
            assert secret not in body, secret
        # The seeded secret VALUES must not leak through any field either.
        raw = response.text
        for value in ("enc-smtp-secret", "smtp-login", "alerts@example.test",
                      "enc-gh-secret", "enc-ai-secret", "enc-imap-secret"):
            assert value not in raw
        assert body["monthly_budget"] == 900.0
        assert body["display_name"] == "User view"
        assert body["default_currency"] == "EUR"
        # Effective rates: always present, EUR-anchored.
        assert body["rates"]["EUR"] == 1.0
        assert body["rates"]["USD"] == 1.08
        assert body["rates_updated_at"] is None
    finally:
        db.delete_user_account(user)


def test_get_settings_reflects_display_name_from_user_row():
    db.init_db()
    user = _user("display")
    try:
        db.update_user_display_name(user, "Renamed Person")
        with _client(user) as client:
            body = client.get("/api/web/v1/settings").json()
        assert body["display_name"] == "Renamed Person"
    finally:
        db.delete_user_account(user)


# ── PATCH: the three allowed fields ───────────────────────────────────────────

def test_patch_currency_updates_storage_and_bumps_revision():
    db.init_db()
    user = _user("currency")
    try:
        before = db.get_data_revision(user)
        with _client(user) as client:
            saved = _patch(client, {"currency": " usd "})
        assert saved.status_code == 200, saved.json()
        assert saved.json()["changed"] is True
        assert saved.json()["message"] == "Saved — rates updated for every page."
        assert saved.json()["affected_ids"] == [str(user)]
        assert saved.json()["revision"] == before + 1
        assert db.get_settings(user)["default_currency"] == "USD"
        with _client(user) as client:
            body = client.get("/api/web/v1/settings").json()
        assert body["default_currency"] == "USD"
    finally:
        db.delete_user_account(user)


def test_patch_currency_rejects_unsupported_code():
    db.init_db()
    user = _user("currency-bad")
    try:
        with _client(user) as client:
            rejected = _patch(client, {"currency": "XYZ"})
        assert rejected.status_code == 422
        assert rejected.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert "XYZ" in rejected.json()["detail"]["message"]
        assert db.get_settings(user)["default_currency"] == "EUR"
    finally:
        db.delete_user_account(user)


def test_patch_rates_replace_and_validate():
    db.init_db()
    user = _user("rates")
    try:
        with _client(user) as client:
            saved = _patch(client, {"rates": {"USD": 1.09, "rsd": 117.5}})
        assert saved.status_code == 200, saved.json()
        assert saved.json()["changed"] is True
        stored = db.get_settings(user)["currency_rates"]
        assert stored == {"USD": 1.09, "RSD": 117.5}

        with _client(user) as client:
            body = client.get("/api/web/v1/settings").json()
        assert body["rates"]["USD"] == 1.09
        assert body["rates"]["RSD"] == 117.5
        assert body["rates"]["EUR"] == 1.0

        # zero / negative rates are the legacy form guard
        for bad in ({"USD": 0}, {"USD": -1.2}):
            rejected = _patch(client, {"rates": bad})
            assert rejected.status_code == 422, bad
            assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"
        # EUR is the anchor — never an editable rate
        rejected = _patch(client, {"rates": {"EUR": 2.0}})
        assert rejected.status_code == 422
        assert rejected.json()["detail"]["code"] == "MUTATION_REJECTED"
        # unknown currency keys are rejected (allowlist, never stored)
        rejected = _patch(client, {"rates": {"XYZ": 1.5}})
        assert rejected.status_code == 422
        assert rejected.json()["detail"]["code"] == "MUTATION_REJECTED"
        assert "XYZ" not in (db.get_settings(user)["currency_rates"] or {})
        assert db.get_data_revision(user) == saved.json()["revision"]
    finally:
        db.delete_user_account(user)


def test_patch_rates_reject_nan():
    db.init_db()
    user = _user("rates-nan")
    try:
        with _client(user) as client:
            # A raw NaN literal (Python's json.loads tolerates it) must be
            # rejected by the request model — allow_inf_nan=False + gt=0 —
            # so a non-finite rate can never reach the hash or the storage.
            rejected = client.patch(
                "/api/web/v1/settings",
                headers={"X-CSRF-Token": "t",
                         "Content-Type": "application/json"},
                content='{"rates": {"USD": NaN}}')
        assert rejected.status_code == 422
        assert rejected.json()["error"]["code"] == "VALIDATION_ERROR"
        assert db.get_settings(user)["currency_rates"] is None
    finally:
        db.delete_user_account(user)


def test_patch_display_name_updates_user_row_and_household_view():
    db.init_db()
    user = _user("name")
    try:
        household_id, _code = db.create_household(user, "Name House")
        before = db.get_household_members(household_id)
        assert before[0]["display_name"] == "User name"
        rev_before = db.get_data_revision(user)
        with _client(user) as client:
            saved = _patch(client, {"display_name": "  Prim Person  "})
        assert saved.status_code == 200, saved.json()
        assert saved.json()["changed"] is True
        assert saved.json()["message"] == "Name updated!"
        assert db.get_user_by_username(f"settings_name")["display_name"] \
            == "Prim Person"
        # visible where legacy shows it: the household member list
        assert db.get_household_members(household_id)[0]["display_name"] \
            == "Prim Person"
        assert db.get_data_revision(user) == rev_before + 1
        with _client(user) as client:
            body = client.get("/api/web/v1/settings").json()
        assert body["display_name"] == "Prim Person"
    finally:
        db.delete_user_account(user)


def test_patch_combined_fields_single_bump():
    db.init_db()
    user = _user("combined")
    try:
        before = db.get_data_revision(user)
        with _client(user) as client:
            saved = _patch(client, {"currency": "GBP", "rates": {"GBP": 0.86},
                                    "display_name": "Combined Person"})
        assert saved.status_code == 200, saved.json()
        assert saved.json()["changed"] is True
        assert saved.json()["revision"] == before + 1   # ONE bump for the batch
        stored = db.get_settings(user)
        assert stored["default_currency"] == "GBP"
        assert stored["currency_rates"] == {"GBP": 0.86}
        assert db.get_user_by_username("settings_combined")["display_name"] \
            == "Combined Person"
    finally:
        db.delete_user_account(user)


def test_patch_noop_returns_changed_false():
    db.init_db()
    user = _user("noop")
    try:
        with _client(user) as client:
            # currency already EUR → nothing to write
            first = _patch(client, {"currency": "EUR"})
            assert first.status_code == 200
            assert first.json()["changed"] is False
            assert first.json()["message"] == "Settings unchanged."
            # rates round-trip: identical map → no-op, no revision bump
            rates_save = _patch(client, {"rates": {"USD": 1.08}})
            assert rates_save.json()["changed"] is True
            after = db.get_data_revision(user)
            noop = _patch(client, {"rates": {"USD": 1.08}})
            assert noop.status_code == 200
            assert noop.json()["changed"] is False
            assert noop.json()["revision"] is None
            assert db.get_data_revision(user) == after
        # display_name round-trip: seed the name, then re-send it
        db.update_user_display_name(user, "Same Name")
        rev_named = db.get_data_revision(user)
        with _client(user) as client:
            again = _patch(client, {"display_name": "Same Name"})
        assert again.status_code == 200
        assert again.json()["changed"] is False
        assert db.get_data_revision(user) == rev_named
    finally:
        db.delete_user_account(user)


def test_patch_rejects_unknown_and_out_of_scope_fields():
    db.init_db()
    user = _user("reject")
    try:
        out_of_scope = {
            "monthly_budget": 5000.0, "bill_reminder_days": 9,
            "fun_money": 100.0, "salary_day": 3,
            "smtp_host": "smtp.example.test", "alert_email": "x@y.test",
            "gh_token_enc": "tok", "imap_user": "inbox@x.test",
            "password": "hunter2", "email_alerts": True,
        }
        with _client(user) as client:
            for field, value in out_of_scope.items():
                rejected = _patch(client, {field: value})
                assert rejected.status_code == 422, field
                assert rejected.json()["error"]["code"] == "VALIDATION_ERROR", field
            nonsense = _patch(client, {"nonsense": True})
        assert nonsense.status_code == 422
        assert nonsense.json()["error"]["code"] == "VALIDATION_ERROR"
        # none of the out-of-scope values were stored
        stored = db.get_settings(user)
        for field, value in out_of_scope.items():
            if field in ("password",):
                continue
            assert stored.get(field) != value, field
    finally:
        db.delete_user_account(user)


# ── Idempotency (settings.update) ─────────────────────────────────────────────

def test_patch_idempotency_replay_byte_identical_no_double_write():
    db.init_db()
    user = _user("idem")
    other = _user("idem-other")
    try:
        with _client(user) as client:
            first = _patch(client, {"currency": "USD"}, key="set-1")
            rev_after_first = db.get_data_revision(user)
            replay = _patch(client, {"currency": "USD"}, key="set-1")
            mismatch = _patch(client, {"currency": "GBP"}, key="set-1")
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()          # byte-identical replay
        assert db.get_data_revision(user) == rev_after_first   # no double write
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
        assert db.get_settings(user)["default_currency"] == "USD"

        # claims are ACTOR-scoped: the same key is a fresh intent for another
        # user, and scopes are per-operation (refresh ≠ update)
        with _client(other) as client:
            theirs = _patch(client, {"currency": "USD"}, key="set-1")
            assert theirs.status_code == 200
            same_key_refresh = _refresh(client, key="set-1")
        assert same_key_refresh.status_code == 200
    finally:
        db.delete_user_account(user)
        db.delete_user_account(other)


# ── Revision check (NJO-10) ───────────────────────────────────────────────────

def test_patch_with_a_stale_revision_conflicts_and_writes_nothing():
    db.init_db()
    user = _user("stale")
    try:
        with _client(user) as client:
            stale = client.get("/api/web/v1/settings").json()["revision"]
            assert _patch(client, {"currency": "USD"}, revision=stale) \
                .status_code == 200
            before = db.get_data_revision(user)
            conflict = _patch(client, {"currency": "GBP",
                                       "display_name": "Too late"},
                              key="stale-1", revision=stale)
            assert conflict.status_code == 409
            assert conflict.json()["detail"]["code"] \
                == "SETTINGS_REVISION_CONFLICT"
            view = client.get("/api/web/v1/settings").json()
            assert view["default_currency"] == "USD"
            assert view["display_name"] == "User stale"
            assert db.get_data_revision(user) == before

            # the rejected attempt gave its key back
            retry = _patch(client, {"currency": "GBP",
                                    "display_name": "Too late"},
                           key="stale-1", revision=view["revision"])
            assert retry.status_code == 200

            missing = client.patch("/api/web/v1/settings",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"currency": "EUR"})
            assert missing.status_code == 428
            assert missing.json()["detail"]["code"] \
                == "SETTINGS_REVISION_REQUIRED"
    finally:
        db.delete_user_account(user)


def test_only_edits_of_the_same_fields_move_the_revision():
    db.init_db()
    user = _user("scope")
    try:
        with _client(user) as client:
            def revision():
                return client.get("/api/web/v1/settings").json()["revision"]
            first = revision()
            db.save_settings(user, {"monthly_budget": 900.0,
                                    "ai_provider": "api"})
            db.bump_data_revision(user)
            assert revision() == first
            # writes of the legacy pages and the rate refresh do move it
            db.save_settings(user, {"currency_rates": {"USD": 1.2}})
            second = revision()
            assert second != first
            db.update_user_display_name(user, "Legacy Name")
            assert revision() not in (first, second)
    finally:
        db.delete_user_account(user)


def test_failed_patch_leaves_no_partial_write(monkeypatch):
    """Currency, name and revision bump share one transaction."""
    db.init_db()
    user = _user("atomic")
    try:
        before = db.get_data_revision(user)

        def broken(*args, **kwargs):
            raise RuntimeError("disk full")

        body = {"currency": "USD", "display_name": "Half"}
        with _client(user) as client:
            with monkeypatch.context() as patch:
                patch.setattr(db, "update_user_display_name", broken)
                with pytest.raises(RuntimeError):
                    _patch(client, body, key="atomic-1")
            assert db.get_settings(user)["default_currency"] == "EUR"
            assert db.get_data_revision(user) == before
            assert _patch(client, body, key="atomic-1").status_code == 200
        assert db.get_settings(user)["default_currency"] == "USD"
    finally:
        db.delete_user_account(user)


# ── Auth + CSRF over the REAL app ─────────────────────────────────────────────

def test_settings_routes_require_authentication():
    from server.desktop.app import app as desktop_app
    with TestClient(desktop_app) as client:
        for method, path, kwargs in (
            ("get", "/api/web/v1/settings", {}),
            ("patch", "/api/web/v1/settings", {"json": {"currency": "USD"}}),
            ("post", "/api/web/v1/settings/rates/refresh", {"json": {}}),
        ):
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 401, path
            assert response.json() == {
                "error": {"code": "UNAUTHENTICATED",
                          "message": "Authentication required",
                          "details": None}}


def test_settings_mutations_require_csrf(tmp_path):
    client, _csrf_token, user = _web_session_user(tmp_path)
    try:
        get_response = client.get("/api/web/v1/settings")
        assert get_response.status_code == 200   # read control: auth passed
        for method, path, body in (
            ("patch", "/api/web/v1/settings", {"currency": "USD"}),
            ("post", "/api/web/v1/settings/rates/refresh", {}),
        ):
            response = getattr(client, method)(path, json=body)
            assert response.status_code == 403, path
            assert response.json() == {
                "error": {"code": "CSRF_INVALID",
                          "message": "CSRF token is missing or invalid",
                          "details": None}}
        authorized = client.patch("/api/web/v1/settings",
                                  headers={"X-CSRF-Token": _csrf_token},
                                  json={"currency": "USD"})
        assert authorized.status_code != 403
    finally:
        client.close()
        db.delete_user_account(user)


# ── Rates refresh action ──────────────────────────────────────────────────────

class FakeResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _url_of(req) -> str:
    return getattr(req, "full_url", req)


def test_rates_refresh_success_updates_visible_rates(monkeypatch):
    db.init_db()
    user = _user("refresh-ok")
    try:
        def fake_urlopen(req, timeout=3):
            if "frankfurter" in _url_of(req):
                return FakeResponse({"rates": {"USD": 1.10, "GBP": 0.84,
                                               "RSD": None}})
            return FakeResponse({"result": "success",
                                 "rates": {"RSD": 117.5, "BAM": 1.9558,
                                           "CHF": 0.93, "HRK": 7.53,
                                           "HUF": 401.0, "RON": 5.05,
                                           "BGN": 1.9558, "PLN": 4.31,
                                           "CZK": 25.1}})

        monkeypatch.setattr(rates.urllib.request, "urlopen", fake_urlopen)
        before = db.get_data_revision(user)
        with _client(user) as client:
            refreshed = _refresh(client)
            assert refreshed.status_code == 200, refreshed.json()
            assert refreshed.json()["changed"] is True
            assert refreshed.json()["message"].startswith("Rates refreshed!")
            assert refreshed.json()["revision"] == before + 1
            body = client.get("/api/web/v1/settings").json()
        assert body["rates"]["USD"] == 1.10
        assert body["rates"]["RSD"] == 117.5
        assert body["rates_updated_at"] is not None
        assert db.get_settings(user)["rates_updated_at"] is not None

        # keyed replay: byte-identical cached outcome, no second fetch/write
        keyed = _user("refresh-ok-b")
        try:
            with _client(keyed) as client:
                first = _refresh(client, key="refresh-1")
                rev = db.get_data_revision(keyed)
                second = _refresh(client, key="refresh-1")
            assert first.status_code == second.status_code == 200
            assert second.json() == first.json()
            assert db.get_data_revision(keyed) == rev
        finally:
            db.delete_user_account(keyed)
    finally:
        db.delete_user_account(user)


def test_rates_refresh_failure_keeps_stored_rates_exact_message(monkeypatch):
    db.init_db()
    user = _user("refresh-fail")
    try:
        db.save_settings(user, {"currency_rates": {"USD": 1.08},
                                "default_currency": "USD"})
        rev_before = db.get_data_revision(user)

        def fake_urlopen(req, timeout=3):
            raise OSError("network down")

        monkeypatch.setattr(rates.urllib.request, "urlopen", fake_urlopen)
        with _client(user) as client:
            failed = _refresh(client)
        # decision 7: 200 + changed=false + the EXACT legacy message
        assert failed.status_code == 200
        assert failed.json() == {
            "changed": False, "revision": None, "affected_ids": [],
            "undo_token": None, "message": RATES_FAILURE_MESSAGE,
        }
        # stored rates untouched, timestamp untouched, no revision bump
        stored = db.get_settings(user)
        assert stored["currency_rates"] == {"USD": 1.08}
        assert stored["rates_updated_at"] is None
        assert db.get_data_revision(user) == rev_before

        # the failed outcome is cached: a keyed retry replays it byte-identical
        with _client(user) as client:
            first = _refresh(client, key="refresh-fail-1")
            replay = _refresh(client, key="refresh-fail-1")
        assert first.json() == replay.json()
        assert replay.json()["message"] == RATES_FAILURE_MESSAGE
    finally:
        db.delete_user_account(user)


# ── Two-user isolation ────────────────────────────────────────────────────────

def test_two_users_settings_are_isolated():
    db.init_db()
    alice = _user("iso-a")
    bob = _user("iso-b")
    try:
        with _client(alice) as client:
            assert _patch(client, {"currency": "USD"}).status_code == 200
        with _client(bob) as client:
            assert client.get("/api/web/v1/settings").json()["default_currency"] \
                == "EUR"
            assert _patch(client, {"rates": {"USD": 2.0}}).status_code == 200
        with _client(alice) as client:
            body = client.get("/api/web/v1/settings").json()
        assert body["default_currency"] == "USD"
        assert body["rates"]["USD"] == 1.08     # bob's map never leaks
        with _client(bob) as client:
            body = client.get("/api/web/v1/settings").json()
        assert body["rates"]["USD"] == 2.0
        assert body["default_currency"] == "EUR"
    finally:
        db.delete_user_account(alice)
        db.delete_user_account(bob)
