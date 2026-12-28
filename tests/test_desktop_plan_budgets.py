"""Wave 5C-1 — desktop Plan budget CRUD backend (bounded entry).

Bare-app FastAPI tests mirroring tests/test_desktop_activity_mutations.py:
the route module is registered on a stub app with a stub principal and a
stub CSRF dependency. Envelope codes are read from
response.json()["detail"]["code"]; pydantic rejections are read from the
project VALIDATION_ERROR envelope (the bare app registers the shared
domain.errors handler for RequestValidationError only).

The service under test (services/budget_commands.py) owns the ENTIRE
idempotency lifecycle (claim-first, replay, release-on-failure) copied from
services/receipt_commands.py — upsert-by-scope is naturally idempotent, so
release-on-failure stays burn-safe.
"""

from datetime import date
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

import db
from auth import hash_password
from domain.errors import validation_error as _validation_error
from tests.desktop_client import FreshPageClient

_ROOT = Path(__file__).resolve().parents[1]


def _user(suffix: str) -> int:
    username = f"plan_budgets_{suffix}"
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


def _upsert(client: TestClient, **payload) -> object:
    return client.post("/api/web/v1/plan/budgets",
                       headers={"X-CSRF-Token": "t"}, json=payload)


def _first_row(user_id: int):
    frame = db.get_budgets(user_id)
    assert not frame.empty
    return frame.iloc[0]


# ── Upsert ────────────────────────────────────────────────────────────────────

def test_upsert_creates_row_audit_and_bumps_revision():
    db.init_db()
    user_id = _user("create")
    try:
        before = db.get_data_revision(user_id)
        with _client(user_id) as client:
            response = _upsert(client, year=2026, month=8,
                               category="Groceries", subcategory="",
                               amount=250.0)
        assert response.status_code == 200
        body = response.json()
        assert body["changed"] is True
        assert body["message"] == "Budget saved."
        assert body["revision"] == db.get_data_revision(user_id)
        assert body["revision"] > before
        assert len(body["affected_ids"]) == 1

        row = _first_row(user_id)
        assert row["id"] == int(body["affected_ids"][0])
        assert (row["year"], row["month"]) == (2026, 8)
        assert row["category"] == "Groceries"
        assert row["subcategory"] == ""
        assert row["budgeted_eur"] == 250.0

        audit = db.get_audit_log(user_id)
        assert (audit["action"] == "CREATE").any()
        # db.add_budget logs CREATE with record_id "new" (the row id does
        # not exist until the in-transaction flush) and the payload as
        # details — asserting the audited scope keeps this honest.
        create = audit[audit["action"] == "CREATE"].iloc[0]
        assert create["table_name"] == "budgets"
        assert "Groceries" in str(create["details"])
        assert "2026" in str(create["details"])
    finally:
        db.delete_user_account(user_id)


def test_upsert_converts_non_eur_with_user_rates():
    db.init_db()
    user_id = _user("fx")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        with _client(user_id) as client:
            response = _upsert(client, year=2026, month=8,
                               category="Groceries", subcategory="",
                               amount=100.0, currency="USD")
        assert response.status_code == 200
        assert _first_row(user_id)["budgeted_eur"] == 50.0
    finally:
        db.delete_user_account(user_id)


def test_upsert_same_scope_updates_instead_of_duplicating():
    db.init_db()
    user_id = _user("upsert")
    try:
        with _client(user_id) as client:
            first = _upsert(client, year=2026, month=8,
                            category="Groceries", subcategory="",
                            amount=100.0)
            second = _upsert(client, year=2026, month=8,
                             category="Groceries", subcategory="",
                             amount=300.0)
        assert first.status_code == second.status_code == 200
        assert (first.json()["affected_ids"]
                == second.json()["affected_ids"])
        frame = db.get_budgets(user_id)
        assert len(frame) == 1
        assert frame.iloc[0]["budgeted_eur"] == 300.0
        audit = db.get_audit_log(user_id)
        assert (audit["action"] == "UPDATE").any()
    finally:
        db.delete_user_account(user_id)


# ── Validation matrix ────────────────────────────────────────────────────────

def _rejected(client: TestClient, payload: dict, code: str,
              details: dict | None = None):
    response = client.post("/api/web/v1/plan/budgets",
                           headers={"X-CSRF-Token": "t"}, json=payload)
    assert response.status_code == 422, payload
    detail = response.json()["detail"]
    assert detail["code"] == code, (payload, detail)
    if details is not None:
        assert detail.get("details") == details
    return response


def test_upsert_validation_matrix():
    db.init_db()
    user_id = _user("matrix")
    try:
        with _client(user_id) as client:
            base = {"year": 2026, "month": 8, "category": "Groceries",
                    "subcategory": "", "amount": 10.0}
            for bad in (dict(base, year=1999), dict(base, year=2101),
                        dict(base, month=0), dict(base, month=13)):
                _rejected(client, bad, "MUTATION_REJECTED")
            _rejected(client, dict(base, category="Nope"),
                      "MUTATION_REJECTED")
            _rejected(client, dict(base, category="Dining Out",
                                   subcategory="Nope"),
                      "MUTATION_REJECTED")
            # valid subcategory control
            ok = _upsert(client, year=2026, month=8, category="Dining Out",
                         subcategory="Coffee & Snacks", amount=40.0)
            assert ok.status_code == 200
            _rejected(client, dict(base, currency="XXX"),
                      "UNSUPPORTED_CURRENCY",
                      details={"currency": "XXX"})
            # > 1M EUR AFTER conversion (USD 0.5 → 1 USD = 2 EUR)
            db.save_settings(user_id, {"currency_rates": {"USD": 0.5}})
            _rejected(client, dict(base, amount=600_000.0, currency="USD"),
                      "MUTATION_REJECTED")
        frame = db.get_budgets(user_id)
        assert len(frame) == 1  # only the control row survived
    finally:
        db.delete_user_account(user_id)


def test_upsert_payload_level_amounts_rejected_with_validation_envelope():
    db.init_db()
    user_id = _user("pydantic")
    try:
        with _client(user_id) as client:
            for amount in (0, -5):
                response = _upsert(client, year=2026, month=8,
                                   category="Groceries", subcategory="",
                                   amount=amount)
                assert response.status_code == 422, amount
                assert (response.json()["error"]["code"]
                        == "VALIDATION_ERROR")
            for raw in (b'{"year": 2026, "month": 8, "category": '
                        b'"Groceries", "subcategory": "", "amount": NaN}',
                        b'{"year": 2026, "month": 8, "category": '
                        b'"Groceries", "subcategory": "", "amount": 1e999}'):
                response = client.post(
                    "/api/web/v1/plan/budgets",
                    headers={"X-CSRF-Token": "t",
                             "Content-Type": "application/json"},
                    content=raw)
                assert response.status_code == 422, raw
                assert (response.json()["error"]["code"]
                        == "VALIDATION_ERROR")
        assert db.get_budgets(user_id).empty
    finally:
        db.delete_user_account(user_id)


# ── Idempotency ───────────────────────────────────────────────────────────────

_UPSERT_PAYLOAD = {"year": 2026, "month": 8, "category": "Groceries",
                   "subcategory": "", "amount": 120.0, "currency": "EUR"}


def test_upsert_idempotency_replays_and_rejects_key_reuse():
    db.init_db()
    user_id = _user("idem")
    try:
        with _client(user_id) as client:
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "bud-1"}
            first = client.post("/api/web/v1/plan/budgets", headers=headers,
                                json=_UPSERT_PAYLOAD)
            replay = client.post("/api/web/v1/plan/budgets",
                                 headers=headers, json=_UPSERT_PAYLOAD)
            mismatch = client.post("/api/web/v1/plan/budgets",
                                   headers=headers,
                                   json=dict(_UPSERT_PAYLOAD, amount=999.0))
        assert first.status_code == replay.status_code == 200
        assert replay.json() == first.json()
        assert mismatch.status_code == 409
        assert (mismatch.json()["detail"]["code"]
                == "IDEMPOTENCY_KEY_REUSED")
        assert len(db.get_budgets(user_id)) == 1
    finally:
        db.delete_user_account(user_id)


# ── Delete ────────────────────────────────────────────────────────────────────

def _created_id(client: TestClient, **payload) -> int:
    response = _upsert(client, **payload)
    assert response.status_code == 200
    return int(response.json()["affected_ids"][0])


def test_delete_budget_removes_row_audits_and_bumps_revision():
    db.init_db()
    user_id = _user("delete")
    try:
        with _client(user_id) as client:
            budget_id = _created_id(client, year=2026, month=8,
                                    category="Groceries", subcategory="",
                                    amount=100.0)
            before = db.get_data_revision(user_id)
            response = client.delete(
                f"/api/web/v1/plan/budgets/{budget_id}",
                headers={"X-CSRF-Token": "t"})
        assert response.status_code == 200
        body = response.json()
        assert body["changed"] is True
        assert body["message"] == "Budget deleted."
        assert body["affected_ids"] == [str(budget_id)]
        assert body["revision"] == db.get_data_revision(user_id)
        assert body["revision"] > before
        assert db.get_budgets(user_id).empty
        audit = db.get_audit_log(user_id)
        deleted = audit[audit["action"] == "DELETE"]
        assert not deleted.empty
        assert (deleted["table_name"] == "budgets").any()
    finally:
        db.delete_user_account(user_id)


def test_delete_budget_404_for_other_user_and_already_deleted():
    db.init_db()
    first, second = _user("owner"), _user("intruder")
    try:
        with _client(first) as client:
            budget_id = _created_id(client, year=2026, month=8,
                                    category="Groceries", subcategory="",
                                    amount=100.0)
        with _client(second) as intruder:
            stolen = intruder.delete(
                f"/api/web/v1/plan/budgets/{budget_id}",
                headers={"X-CSRF-Token": "t"})
        assert stolen.status_code == 404
        assert stolen.json()["detail"]["code"] == "BUDGET_NOT_FOUND"

        with _client(first) as client:
            gone = client.delete(f"/api/web/v1/plan/budgets/{budget_id}",
                                 headers={"X-CSRF-Token": "t"})
            again = client.delete(f"/api/web/v1/plan/budgets/{budget_id}",
                                  headers={"X-CSRF-Token": "t"})
        assert gone.status_code == 200
        assert again.status_code == 404
        assert again.json()["detail"]["code"] == "BUDGET_NOT_FOUND"
        assert "possibly already deleted" in again.json()["detail"]["message"]
        # The owner's delete succeeded (and the intruder never could touch
        # the row: their 404 arrived while it still existed, proven by the
        # 200 above) — nothing is left.
        assert db.get_budgets(first).empty
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


def test_delete_unfinished_claim_reports_unknown_outcome():
    db.init_db()
    user_id = _user("crash")
    try:
        with _client(user_id) as client:
            budget_id = _created_id(client, year=2026, month=8,
                                    category="Groceries", subcategory="",
                                    amount=100.0)
        from services import budget_commands as bc
        # hash fidelity: seed the EXACT request shape the service hashes
        # (the delete's client payload is just the target budget id).
        with db.get_session() as session:
            db._claim_idempotency(
                session, user_id, bc.DELETE_OPERATION, "bud-crash-1",
                bc.request_hash({"budget_id": budget_id}))
        with _client(user_id) as client:
            response = client.delete(
                f"/api/web/v1/plan/budgets/{budget_id}",
                headers={"X-CSRF-Token": "t", "Idempotency-Key": "bud-crash-1"})
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["code"] == "IDEMPOTENCY_UNKNOWN_OUTCOME"
        assert "NEW key" in detail["message"]
        assert not db.get_budgets(user_id).empty  # never double-applied
    finally:
        db.delete_user_account(user_id)


# ── Overall monthly budget ────────────────────────────────────────────────────

def test_overall_budget_saves_setting_and_bumps_revision():
    db.init_db()
    user_id = _user("overall")
    try:
        before = db.get_data_revision(user_id)
        with _client(user_id) as client:
            response = client.post("/api/web/v1/plan/budgets/overall",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"amount": 2500.0})
        assert response.status_code == 200
        body = response.json()
        assert body["changed"] is True
        assert body["message"] == "Overall monthly budget saved."
        assert body["affected_ids"] == []
        assert body["revision"] == db.get_data_revision(user_id)
        assert body["revision"] > before
        assert db.get_settings(user_id)["monthly_budget"] == 2500.0
    finally:
        db.delete_user_account(user_id)


def test_overall_budget_converts_currency_and_enforces_cap():
    db.init_db()
    user_id = _user("overall-cap")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        with _client(user_id) as client:
            converted = client.post("/api/web/v1/plan/budgets/overall",
                                    headers={"X-CSRF-Token": "t"},
                                    json={"amount": 100.0, "currency": "USD"})
            assert converted.status_code == 200
            assert db.get_settings(user_id)["monthly_budget"] == 50.0
            over_cap = client.post("/api/web/v1/plan/budgets/overall",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"amount": 10_000_000.01})
            assert over_cap.status_code == 422
            assert (over_cap.json()["detail"]["code"] == "MUTATION_REJECTED")
            assert db.get_settings(user_id)["monthly_budget"] == 50.0
            at_cap = client.post("/api/web/v1/plan/budgets/overall",
                                 headers={"X-CSRF-Token": "t"},
                                 json={"amount": 10_000_000.0})
        assert at_cap.status_code == 200
        assert db.get_settings(user_id)["monthly_budget"] == 10_000_000.0
    finally:
        db.delete_user_account(user_id)


def test_overall_budget_zero_clears_setting_and_ignores_currency():
    """0 = "no overall budget" — the legacy page's ONLY clear mechanism
    (app_pages/budgets.py:82-95 number_input min_value=0.0, saving 0 stores
    monthly_budget=0.0). Currency is IGNORED when amount == 0: there is
    nothing to convert, so even an unsupported code cannot fail a clear."""
    db.init_db()
    user_id = _user("overall-clear")
    db.save_settings(user_id, {"currency_rates": {"USD": 2.0}})
    try:
        with _client(user_id) as client:
            seeded = client.post("/api/web/v1/plan/budgets/overall",
                                 headers={"X-CSRF-Token": "t"},
                                 json={"amount": 2500.0})
            assert seeded.status_code == 200
            before = db.get_data_revision(user_id)
            cleared = client.post("/api/web/v1/plan/budgets/overall",
                                  headers={"X-CSRF-Token": "t"},
                                  json={"amount": 0})
            assert cleared.status_code == 200
            assert cleared.json()["changed"] is True
            # The client branches on the message: cleared vs saved.
            assert (cleared.json()["message"]
                    == "Overall monthly budget cleared.")
            assert db.get_settings(user_id)["monthly_budget"] == 0.0
            assert db.get_data_revision(user_id) > before
            # Currency is ignored on the clear path — even unsupported ones.
            for currency in ("USD", "XXX"):
                recleared = client.post(
                    "/api/web/v1/plan/budgets/overall",
                    headers={"X-CSRF-Token": "t"},
                    json={"amount": 0, "currency": currency})
                assert recleared.status_code == 200, currency
                assert (db.get_settings(user_id)["monthly_budget"] == 0.0)
                assert (recleared.json()["message"]
                        == "Overall monthly budget cleared.")
            negative = client.post("/api/web/v1/plan/budgets/overall",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"amount": -1})
        assert negative.status_code == 422
        assert (negative.json()["error"]["code"] == "VALIDATION_ERROR")
    finally:
        db.delete_user_account(user_id)


# ── Household writes (shared data revision) ──────────────────────────────────

def test_bump_data_revision_returning_path_commits_cleanly(monkeypatch):
    """Root-cause guard (REQUIRED 2): bump_data_revision's RETURNING path
    must consume EVERY returned row. One row per household member is
    returned; rows left unfetched keep the SQLite statement in progress,
    the commit raises OperationalError, db swallows it, and the read-back
    fallback silently repeats the UPDATE. The fallback must stay
    unreachable for the multi-member primary path."""
    db.init_db()
    owner = _user("bump-owner")
    member = _user("bump-member")
    _household_id, invite_code = db.create_household(owner, "Bump Duo")
    assert db.join_household(member, invite_code)

    def _no_fallback(_user_id):
        raise AssertionError(
            "bump_data_revision fell back to the read-back path: the "
            "RETURNING statement left rows unfetched and the commit failed")

    before_member = db.get_data_revision(member)
    monkeypatch.setattr(db, "get_data_revision", _no_fallback)
    try:
        revision = db.bump_data_revision(member)
    finally:
        monkeypatch.undo()
    try:
        assert revision == before_member + 1
        assert db.get_data_revision(member) == before_member + 1
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)


def test_household_member_upsert_bumps_both_revisions_and_replays():
    """Regression: bump_data_revision's RETURNING path left unfetched rows
    (one per household member), which keeps the SQLite statement in
    progress and breaks the commit — the budget row committed but the
    command crashed with the claim stuck at '{}'. The upsert must commit,
    bump BOTH members' shared revision and leave the claim replayable."""
    db.init_db()
    owner = _user("hh-owner")
    member = _user("hh-member")
    _household_id, invite_code = db.create_household(owner, "Budget Duo")
    assert db.join_household(member, invite_code)
    payload = {"year": 2026, "month": 8, "category": "Groceries",
               "subcategory": "", "amount": 100.0}
    # data_revision starts as a per-user random value (db.py User default),
    # so "both bumped" is asserted as +1 deltas, never as equality.
    before_owner = db.get_data_revision(owner)
    before_member = db.get_data_revision(member)
    try:
        with _client(member) as client:
            first = client.post("/api/web/v1/plan/budgets",
                                headers={"X-CSRF-Token": "t",
                                         "Idempotency-Key": "hh-key-1"},
                                json=payload)
        assert first.status_code == 200, first.json()
        assert not db.get_budgets(member).empty
        after_owner = db.get_data_revision(owner)
        after_member = db.get_data_revision(member)
        assert after_owner == before_owner + 1
        assert after_member == before_member + 1
        assert first.json()["revision"] == after_member
        # No stuck claim: the same key replays the stored result.
        with _client(member) as client:
            replay = client.post("/api/web/v1/plan/budgets",
                                 headers={"X-CSRF-Token": "t",
                                          "Idempotency-Key": "hh-key-1"},
                                 json=payload)
        assert replay.status_code == 200
        assert replay.json() == first.json()
    finally:
        db.delete_user_account(owner)
        db.delete_user_account(member)


# ── Verifier contract pins ───────────────────────────────────────────────────

def test_overall_saved_message_pinned_and_setting_roundtrip():
    db.init_db()
    user_id = _user("overall-saved")
    try:
        with _client(user_id) as client:
            response = client.post("/api/web/v1/plan/budgets/overall",
                                   headers={"X-CSRF-Token": "t"},
                                   json={"amount": 2000.0})
        assert response.status_code == 200
        assert (response.json()["message"]
                == "Overall monthly budget saved.")
        assert db.get_settings(user_id)["monthly_budget"] == 2000.0
    finally:
        db.delete_user_account(user_id)


def test_replay_returns_original_revision_after_interleaved_mutation():
    """A stored idempotent result replays BYTE-IDENTICAL — including the
    ORIGINAL revision — even after later mutations bumped the shared
    revision again."""
    db.init_db()
    user_id = _user("interleave")
    try:
        with _client(user_id) as client:
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "orig-1"}
            payload = {"year": 2026, "month": 8, "category": "Groceries",
                       "subcategory": "", "amount": 120.0}
            first = client.post("/api/web/v1/plan/budgets",
                                headers=headers, json=payload)
            assert first.status_code == 200
            # An interleaved, unrelated mutation bumps the revision.
            interleaved = client.post(
                "/api/web/v1/plan/budgets/overall",
                headers={"X-CSRF-Token": "t"}, json={"amount": 500.0})
            assert interleaved.status_code == 200
            assert (interleaved.json()["revision"]
                    > first.json()["revision"])
            replay = client.post("/api/web/v1/plan/budgets",
                                 headers=headers, json=payload)
        assert replay.status_code == 200
        assert replay.json() == first.json()  # byte-identical, old revision
        assert replay.json()["revision"] == first.json()["revision"]
        assert replay.json()["revision"] < interleaved.json()["revision"]
    finally:
        db.delete_user_account(user_id)


def test_budget_body_rejects_unknown_fields():
    db.init_db()
    user_id = _user("extra-field")
    try:
        with _client(user_id) as client:
            upsert = client.post("/api/web/v1/plan/budgets",
                                 headers={"X-CSRF-Token": "t"},
                                 json={"year": 2026, "month": 8,
                                       "category": "Groceries",
                                       "subcategory": "", "amount": 5.0,
                                       "sneaky": 1})
            overall = client.post("/api/web/v1/plan/budgets/overall",
                                  headers={"X-CSRF-Token": "t"},
                                  json={"amount": 5.0, "sneaky": 1})
        for response in (upsert, overall):
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert db.get_budgets(user_id).empty
    finally:
        db.delete_user_account(user_id)


def test_budget_cap_boundary_exact_and_post_conversion():
    db.init_db()
    user_id = _user("cap-boundary")
    try:
        with _client(user_id) as client:
            at_cap = _upsert(client, year=2026, month=8,
                             category="Groceries", subcategory="",
                             amount=1_000_000.0)
            assert at_cap.status_code == 200
            over_cap = _upsert(client, year=2026, month=9,
                               category="Groceries", subcategory="",
                               amount=1_000_000.0001)
            assert over_cap.status_code == 422
            assert (over_cap.json()["detail"]["code"]
                    == "MUTATION_REJECTED")
            # Same boundary VIA conversion: USD 0.5 → 1 USD = 2 EUR.
            db.save_settings(user_id, {"currency_rates": {"USD": 0.5}})
            via_fx_at_cap = _upsert(client, year=2026, month=8,
                                    category="Groceries", subcategory="",
                                    amount=500_000.0, currency="USD")
            via_fx_over = _upsert(client, year=2026, month=9,
                                  category="Groceries", subcategory="",
                                  amount=500_000.00005, currency="USD")
        assert via_fx_at_cap.status_code == 200
        assert _first_row(user_id)["budgeted_eur"] == 1_000_000.0
        assert via_fx_over.status_code == 422
        assert (via_fx_over.json()["detail"]["code"] == "MUTATION_REJECTED")
    finally:
        db.delete_user_account(user_id)


def test_idempotency_keys_are_scoped_per_budget_operation():
    """The same Idempotency-Key on upsert vs overall sets independent
    claims — no false IDEMPOTENCY_KEY_REUSED across endpoints."""
    db.init_db()
    user_id = _user("key-scope")
    payload = {"year": 2026, "month": 8, "category": "Groceries",
               "subcategory": "", "amount": 90.0}
    try:
        with _client(user_id) as client:
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "shared-1"}
            upsert = client.post("/api/web/v1/plan/budgets",
                                 headers=headers, json=payload)
            overall = client.post("/api/web/v1/plan/budgets/overall",
                                  headers=headers, json={"amount": 300.0})
            upsert_again = client.post("/api/web/v1/plan/budgets",
                                       headers=headers, json=payload)
            overall_again = client.post("/api/web/v1/plan/budgets/overall",
                                        headers=headers,
                                        json={"amount": 300.0})
        assert upsert.status_code == overall.status_code == 200
        assert upsert_again.status_code == overall_again.status_code == 200
        assert upsert_again.json() == upsert.json()
        assert overall_again.json() == overall.json()
        assert len(db.get_budgets(user_id)) == 1
        assert db.get_settings(user_id)["monthly_budget"] == 300.0
    finally:
        db.delete_user_account(user_id)


def test_oversized_idempotency_key_rejected():
    db.init_db()
    user_id = _user("long-key")
    try:
        with _client(user_id) as client:
            response = client.post(
                "/api/web/v1/plan/budgets",
                headers={"X-CSRF-Token": "t",
                         "Idempotency-Key": "k" * 129},  # cap is 128
                json={"year": 2026, "month": 8, "category": "Groceries",
                      "subcategory": "", "amount": 10.0})
        assert response.status_code == 400
        detail = response.json()["detail"]
        assert detail["code"] == "IDEMPOTENCY_KEY_INVALID"
        assert db.get_budgets(user_id).empty
    finally:
        db.delete_user_account(user_id)


# ── GET rows ─────────────────────────────────────────────────────────────────

def test_get_budget_rows_scope_filter_sort_and_rounding():
    db.init_db()
    first, second = _user("rows"), _user("other")
    try:
        with _client(first) as client:
            _upsert(client, year=2026, month=8, category="Groceries",
                    subcategory="", amount=300.0)
            _upsert(client, year=2026, month=8, category="Dining Out",
                    subcategory="Coffee & Snacks", amount=10.123456)
            _upsert(client, year=2026, month=8, category="Dining Out",
                    subcategory="", amount=90.0)
            _upsert(client, year=2026, month=9, category="Groceries",
                    subcategory="", amount=777.0)
            august = client.get("/api/web/v1/plan/budgets",
                                params={"year": 2026, "month": 8})
        with _client(second) as other:
            empty = other.get("/api/web/v1/plan/budgets",
                              params={"year": 2026, "month": 8})
        assert august.status_code == 200
        rows = august.json()["rows"]
        assert [(r["category"], r["subcategory"]) for r in rows] == [
            ("Dining Out", ""), ("Dining Out", "Coffee & Snacks"),
            ("Groceries", ""),
        ]
        assert [r["budgeted_eur"] for r in rows] == [90.0, 10.12, 300.0]
        for row in rows:
            assert set(row) == {"id", "year", "month", "category",
                                "subcategory", "budgeted_eur", "spent_eur",
                                "revision"}
            assert (row["year"], row["month"]) == (2026, 8)
        assert empty.status_code == 200
        assert empty.json()["rows"] == []

        # default = today's year/month
        today = date.today()
        with _client(first) as client:
            default = client.get("/api/web/v1/plan/budgets")
        assert default.status_code == 200
        assert all((r["year"], r["month"])
                   == (today.year, today.month)
                   for r in default.json()["rows"])
    finally:
        db.delete_user_account(first)
        db.delete_user_account(second)


# ── NJO-46: suggestions, spending per row, all months ─────────────────────────

def _spend(user_id, day, amount, category="Dining Out", subcategory=""):
    db.add_expense(user_id, {
        "date": day, "category": category, "subcategory": subcategory,
        "description": "x", "amount": amount, "currency": "EUR",
        "amount_eur": amount})


def test_suggestions_match_the_legacy_page_and_save_nothing():
    user_id = _user("suggest")
    path = "/api/web/v1/plan/budgets/suggestions"
    try:
        with _client(user_id) as client:
            _spend(user_id, date(2026, 1, 5), 100)
            _spend(user_id, date(2026, 2, 5), 110)
            assert client.get(path).json() == []        # two months only
            _spend(user_id, date(2026, 3, 5), 120)
            _spend(user_id, date(2026, 3, 6), 90, category="Transport")
            suggested = client.get(path).json()
        # Mean plus one step of the linear trend: 110 + 10, and 30 + 45.
        assert suggested == [{"category": "Dining Out", "amount_eur": 120.0},
                             {"category": "Transport", "amount_eur": 75.0}]
        assert db.get_budgets(user_id).empty

        page = AppTest.from_file(str(_ROOT / "app.py"), default_timeout=60)
        for key, value in {
                "authenticated": True, "user_id": user_id, "username": "suggest",
                "display_name": "S", "household_id": None,
                "onboarding_complete": True, "onboarding_step": 0}.items():
            page.session_state[key] = value
        page.run()
        page.switch_page(str(_ROOT / "app_pages" / "budgets.py"))
        page.run()
        next(b for b in page.button
             if b.label == "Suggest from my history").click().run()
        assert not page.exception
        text = [item.value for item in page.markdown]
        for item in suggested:
            assert (f"- **{item['category']}** · "
                    f"€{item['amount_eur']:,.2f}") in text
    finally:
        db.delete_user_account(user_id)


def test_rows_of_all_months_with_their_spending_and_the_overall_budget():
    user_id = _user("spent")
    today = date.today()
    try:
        with _client(user_id) as client:
            for month, subcategory in ((2, ""), (3, ""), (3, "Coffee & Snacks")):
                _upsert(client, year=2025, month=month, category="Dining Out",
                        subcategory=subcategory, amount=100.0)
            _spend(user_id, date(2025, 3, 1), 30, subcategory="Coffee & Snacks")
            _spend(user_id, date(2025, 3, 31), 12.5)
            _spend(user_id, date(2025, 3, 31), 500, category="Transport")
            _spend(user_id, today, 40, category="Transport")
            db.save_settings(user_id, {"monthly_budget": 800.0})
            body = client.get("/api/web/v1/plan/budgets",
                              params={"all_months": True}).json()
        assert [(r["month"], r["subcategory"], r["spent_eur"])
                for r in body["rows"]] == [
            (3, "", 42.5), (3, "Coffee & Snacks", 30), (2, "", 0)]
        assert (body["overall_budget_eur"], body["month_spent_eur"]) == (800, 40)
    finally:
        db.delete_user_account(user_id)


# ── 5E-0b rework: POST-COMMIT failures keep the claim; PRE-write rejections
#    (read-only not-found paths) must RELEASE it ──────────────────────────────

def _fail_first_bump(monkeypatch) -> dict:
    """db.bump_data_revision raises ONCE (the forced post-write failure),
    then behaves — mirroring the savings suite's crash-window helper."""
    real_bump = db.bump_data_revision
    state = {"calls": 0}

    def flaky_bump(user_id, *args, **kwargs):
        state["calls"] += 1
        if state["calls"] == 1:
            raise RuntimeError("revision store exploded")
        return real_bump(user_id, *args, **kwargs)

    monkeypatch.setattr(db, "bump_data_revision", flaky_bump)
    return state


def _claim_row(user_id: int, operation: str, key: str):
    """Fresh-session read of a durable claim row (None = no claim)."""
    with db.get_session() as session:
        return session.query(db.MutationIdempotency).filter(
            db.MutationIdempotency.actor_id == int(user_id),
            db.MutationIdempotency.operation == operation,
            db.MutationIdempotency.key == key,
        ).one_or_none()


def test_upsert_post_write_bump_failure_keeps_claim_never_reexecutes(
        monkeypatch):
    """REQUIRED (5E-0b rework F2): db.add_budget commits the row, then the
    service's own bump_data_revision raises — a POST-COMMIT failure. The
    claim must stay (result-less) and the same-key retry must surface 409
    BudgetIdempotencyUnknownOutcome; add_budget is NEVER re-executed (the
    row count is unchanged by the retry)."""
    db.init_db()
    user_id = _user("pc-upsert")
    try:
        with _client(user_id) as client:
            state = _fail_first_bump(monkeypatch)
            real_add = db.add_budget
            add_calls = {"count": 0}

            def counting_add(*args, **kwargs):
                add_calls["count"] += 1
                return real_add(*args, **kwargs)

            monkeypatch.setattr(db, "add_budget", counting_add)
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-up-1"}
            payload = {"year": 2026, "month": 8, "category": "Groceries",
                       "subcategory": "", "amount": 250.0}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/budgets", headers=headers,
                            json=payload)
            assert state["calls"] == 1
            assert add_calls["count"] == 1            # the write ran once
            assert len(db.get_budgets(user_id)) == 1  # and committed
            # the claim was NOT released by the post-commit failure
            from services import budget_commands as bc
            assert _claim_row(user_id, bc.UPSERT_OPERATION,
                              "pc-up-1") is not None
            retry = client.post("/api/web/v1/plan/budgets", headers=headers,
                                json=payload)
        assert retry.status_code == 409, retry.json()
        assert (retry.json()["detail"]["code"]
                == "IDEMPOTENCY_UNKNOWN_OUTCOME")
        assert add_calls["count"] == 1                # NEVER re-executed
        assert len(db.get_budgets(user_id)) == 1
    finally:
        db.delete_user_account(user_id)


def test_overall_budget_post_write_bump_failure_keeps_claim(monkeypatch):
    """REQUIRED (5E-0b rework F2): save_settings commits the overall budget,
    then the post-write bump raises — the same-key retry must replay 409
    BudgetIdempotencyUnknownOutcome, never re-run save_settings."""
    db.init_db()
    user_id = _user("pc-overall")
    try:
        with _client(user_id) as client:
            state = _fail_first_bump(monkeypatch)
            real_save = db.save_settings
            save_calls = {"count": 0}

            def counting_save(*args, **kwargs):
                save_calls["count"] += 1
                return real_save(*args, **kwargs)

            monkeypatch.setattr(db, "save_settings", counting_save)
            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-ovr-1"}
            with pytest.raises(RuntimeError):
                client.post("/api/web/v1/plan/budgets/overall",
                            headers=headers,
                            json={"amount": 900.0, "currency": "EUR"})
            assert state["calls"] == 1
            assert save_calls["count"] == 1
            assert round(float(db.get_settings(user_id)["monthly_budget"]
                               or 0.0), 2) == 900.0   # the write committed
            retry = client.post("/api/web/v1/plan/budgets/overall",
                                headers=headers,
                                json={"amount": 900.0, "currency": "EUR"})
        assert retry.status_code == 409, retry.json()
        assert (retry.json()["detail"]["code"]
                == "IDEMPOTENCY_UNKNOWN_OUTCOME")
        assert save_calls["count"] == 1               # NEVER re-executed
        assert round(float(db.get_settings(user_id)["monthly_budget"]
                           or 0.0), 2) == 900.0
    finally:
        db.delete_user_account(user_id)


def test_delete_budget_not_found_releases_claim_same_key_retries_404():
    """PIN (5E-0b rework R1): a keyed delete of an ALREADY-ABSENT budget is
    a deterministic PRE-write rejection — delete_budget's not-found path
    only reads (no write-carrying commit), so the claim must be RELEASED
    and the same-key retry must see the documented 404 again (never a 409
    IDEMPOTENCY_UNKNOWN_OUTCOME that permanently burns the key)."""
    from services import budget_commands as bc
    db.init_db()
    user_id = _user("pc-del404")
    try:
        with _client(user_id) as client:
            budget_id = _created_id(client, year=2026, month=8,
                                    category="Groceries", subcategory="",
                                    amount=100.0)
            # remove it keylessly first: the keyed delete below targets an
            # already-absent budget
            assert client.delete(
                f"/api/web/v1/plan/budgets/{budget_id}",
                headers={"X-CSRF-Token": "t"}).status_code == 200

            headers = {"X-CSRF-Token": "t", "Idempotency-Key": "pc-del-1"}
            first = client.delete(f"/api/web/v1/plan/budgets/{budget_id}",
                                  headers=headers)
            assert first.status_code == 404, first.json()
            assert first.json()["detail"]["code"] == "BUDGET_NOT_FOUND"
            # the claim was RELEASED — no result-less row left behind
            assert _claim_row(user_id, bc.DELETE_OPERATION,
                              "pc-del-1") is None
            # the same-key retry: the documented 404 again
            retry = client.delete(f"/api/web/v1/plan/budgets/{budget_id}",
                                  headers=headers)
        assert retry.status_code == 404, retry.json()
        assert retry.json()["detail"]["code"] == "BUDGET_NOT_FOUND"
        assert "possibly already deleted" in retry.json()["detail"]["message"]
    finally:
        db.delete_user_account(user_id)


def test_delete_budget_not_found_releases_claim_at_service_level():
    """PIN (5E-0b rework R1, service level): the same contract through
    delete_budget_checked — the first attempt raises BudgetNotFound with
    the claim released, and the SAME key raises BudgetNotFound again
    (never BudgetIdempotencyUnknownOutcome)."""
    from services import budget_commands as bc
    db.init_db()
    user_id = _user("pc-delsvc")
    try:
        with pytest.raises(bc.BudgetNotFound) as first:
            bc.delete_budget_checked(int(user_id), 999_999, if_match="gone",
                                     idempotency_key="pc-delsvc-1")
        assert first.value.status == 404
        assert _claim_row(user_id, bc.DELETE_OPERATION,
                          "pc-delsvc-1") is None      # released
        with pytest.raises(bc.BudgetNotFound) as retry:
            bc.delete_budget_checked(int(user_id), 999_999, if_match="gone",
                                     idempotency_key="pc-delsvc-1")
        assert retry.value.status == 404              # same key, same 404
    finally:
        db.delete_user_account(user_id)
