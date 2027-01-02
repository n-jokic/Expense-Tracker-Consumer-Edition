"""
Integration tests for the sync API (api.py) using FastAPI's TestClient:
pairing throttling, token auth/expiry, the v2 server-issued cursor (client
`since` is ignored), payload caps, and cross-user isolation.
"""

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import api
from sync_core import PROTOCOL_VERSION
from db import (
    init_db, create_user, delete_user_account, add_expense, get_expenses,
    get_sync_conflicts, update_expense, create_pairing_device,
    complete_pairing, username_exists, get_user_by_username,
    save_settings,
)
from auth import hash_password

TEST_USERNAME = "api_test_user"
TEST_EMAIL    = "api_test@example.com"


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"),
                      "API Tester")
    yield uid
    delete_user_account(uid)


@pytest.fixture()
def client():
    api._pair_attempts.clear()
    api._snapshot_sessions.clear()
    with TestClient(api.app) as c:
        yield c
    api._pair_attempts.clear()
    api._snapshot_sessions.clear()


@pytest.fixture()
def auth_token(test_user):
    dev_id, code = create_pairing_device(test_user)
    token = complete_pairing(code, "Test Phone")
    return token


def _expense(rid="e1", **fields):
    base = {"table": "expenses", "id": rid,
            "fields": {"date": "2025-06-01", "category": "Food & Dining",
                       "description": "Offline", "amount": 5.0,
                       "currency": "EUR", "amount_eur": 5.0}}
    base["fields"].update(fields)
    return base


def test_health(client):
    # The health payload advertises the active sync protocol.
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["protocol_version"] == PROTOCOL_VERSION


def test_https_refuses_a_phone_that_was_paired_without_it(test_user, auth_token):
    """NJO-76: such a phone sent its token in plain text."""
    old = {"Authorization": f"Bearer {auth_token}"}
    code = create_pairing_device(test_user)[1]
    with TestClient(api.app, base_url="https://testserver") as https:
        refused = https.get("/api/v2/bootstrap", headers=old)
        assert refused.status_code == 401
        assert "Pair it again" in refused.json()["error"]["message"]
        token = https.post("/api/pair", json={"code": code, "device_name": "New"}).json()["token"]
        assert https.get("/api/v2/bootstrap",
                         headers={"Authorization": f"Bearer {token}"}).status_code == 200
    with TestClient(api.app) as http:  # EXPENSE_TRACKER_TLS=0
        assert http.get("/api/v2/bootstrap", headers=old).status_code == 200


def test_pair_success_and_invalid_code(client, test_user):
    dev_id, code = create_pairing_device(test_user)
    r = client.post("/api/pair", json={"code": code, "device_name": "Phone"})
    assert r.status_code == 200
    assert r.json()["user_id"] == test_user
    # single-use code — project error envelope, not a raw FastAPI detail
    reused = client.post("/api/pair", json={"code": code})
    assert reused.status_code == 400
    assert reused.json()["error"]["code"] == "PAIRING_CODE_INVALID"
    # junk code
    junk = client.post("/api/pair", json={"code": "ZZZZZZ"})
    assert junk.status_code == 400
    assert junk.json()["error"]["code"] == "PAIRING_CODE_INVALID"


def test_pair_rate_limited(client, test_user):
    for _ in range(5):
        client.post("/api/pair", json={"code": "ZZZZZZ"})
    r = client.post("/api/pair", json={"code": "ZZZZZZ"})
    assert r.status_code == 429
    err = r.json()["error"]
    assert err["code"] == "PAIRING_RATE_LIMITED"
    assert "10 minutes" in err["message"]


def test_sync_requires_valid_token(client):
    r = client.post("/api/v2/sync", json={"changes": []})
    assert r.status_code == 401
    body = r.json()
    assert body["error"]["code"] == "UNAUTHORIZED"
    assert body["error"]["message"]
    assert "detail" not in body
    r = client.post("/api/v2/sync", json={"changes": []},
                    headers={"Authorization": "Bearer bogus"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_unknown_route_uses_error_envelope(client):
    r = client.get("/api/definitely-not-a-route")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ROUTE_NOT_FOUND"


def test_deprecated_v1_sync_route_is_gone(client):
    # Slice 8 retired the v1 transport: exactly one sync generation (v2)
    # remains, so the old /api/sync path must fall through to the standard
    # 404 error envelope, not a deprecated-but-live handler.
    r = client.post("/api/sync", json={"changes": []})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "ROUTE_NOT_FOUND"


def test_sync_creates_record_and_returns_snapshot(client, auth_token):
    r = client.post("/api/v2/sync",
                    json={"changes": [_expense("e1", description="Offline")]},
                    headers={"Authorization": f"Bearer {auth_token}"})
    assert r.status_code == 200
    body = r.json()
    assert body["applied"][0]["status"] == "created"
    assert body["failed"] == []
    assert any(row["id"] == "e1" for row in body["snapshot"]["expenses"])


def test_v2_uses_server_cursor_not_client_since(client, test_user, auth_token):
    # First sync: establishes the device's server-side cursor.
    client.post("/api/v2/sync", json={"changes": []},
                headers={"Authorization": f"Bearer {auth_token}"})

    rid = add_expense(test_user, {
        "date": date(2025, 6, 1), "category": "Food & Dining",
        "subcategory": "", "description": "Lidl", "amount": 5.0,
        "currency": "EUR", "amount_eur": 5.0, "recurring": False, "notes": "old",
    })
    update_expense(test_user, rid, {"notes": "server edit"})

    # A hostile/future client `since` must be IGNORED: the server uses its
    # own recorded last_sync_at, so the server edit still wins as a conflict.
    r = client.post("/api/v2/sync",
                    json={"since": "9999-01-01T00:00:00Z",
                          "changes": [{"table": "expenses", "id": rid,
                                       "fields": {"notes": "phone edit"}}]},
                    headers={"Authorization": f"Bearer {auth_token}"})
    assert r.status_code == 200
    assert r.json()["conflicts"][0]["id"] == rid
    assert get_expenses(test_user).iloc[0]["notes"] == "server edit"
    assert len(get_sync_conflicts(test_user, resolved=False)) == 1


def test_payload_cap_rejects_oversized_changes(client, auth_token):
    changes = [_expense(f"e{i}") for i in range(501)]
    r = client.post("/api/v2/sync", json={"changes": changes},
                    headers={"Authorization": f"Bearer {auth_token}"})
    assert r.status_code == 422
    # Validation failures use the project envelope too (VALIDATION_ERROR).
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert isinstance(err["details"], list) and err["details"]


@pytest.mark.parametrize("chunked", [False, True])
def test_large_body_is_rejected_before_the_token_check(client, monkeypatch, chunked):
    monkeypatch.setattr(api, "MAX_BODY_BYTES", 1000)
    body = b'{"changes": [], "client_name": "' + b"x" * 1000 + b'"}'
    r = client.post("/api/v2/sync", content=iter([body[:600], body[600:]])
                    if chunked else body)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "BODY_TOO_LARGE"
    assert client.post("/api/v2/sync", json={"changes": []}).status_code == 401


def test_name_and_question_have_a_length_limit(client, auth_token):
    r = client.post("/api/pair", json={"code": "X", "device_name": "x" * 81})
    assert r.status_code == 422
    r = client.post("/api/v2/ask", json={"question": "x" * 2001},
                    headers={"Authorization": f"Bearer {auth_token}"})
    assert r.status_code == 422


def test_snapshot_pages_hold_cursor_until_final_page(client, auth_token,
                                                     monkeypatch):
    cursors = []
    touched = []

    def fake_snapshot_page(user_id, since=None, limit=5000, after=None, until=None, resend=()):
        cursors.append(dict(after or {}))
        if not after:
            return {"expenses": [{"id": "row-1"}]}, True, {"expenses": "row-1"}
        return {"expenses": [{"id": "row-2"}]}, False, {"expenses": "row-2"}

    monkeypatch.setattr(api.sync_core, "snapshot_page", fake_snapshot_page)
    monkeypatch.setattr(api.sync_core, "complete_device_snapshot",
                        lambda device_id, cursor: touched.append((device_id, cursor)))

    headers = {"Authorization": f"Bearer {auth_token}"}
    first = client.post("/api/v2/sync",
                        json={"changes": [], "snapshot_page": 0}, headers=headers)
    assert first.status_code == 200
    assert first.json()["truncated"] is True
    assert first.json()["snapshot_page"] == 0
    assert touched == []

    continuation_with_write = client.post(
        "/api/v2/sync",
        json={"snapshot_page": 1, "changes": [_expense("must-not-apply")]},
        headers=headers)
    assert continuation_with_write.status_code == 400
    assert (continuation_with_write.json()["error"]["code"]
            == "SNAPSHOT_PAGE_INVALID")

    final = client.post("/api/v2/sync",
                        json={"changes": [], "snapshot_page": 1}, headers=headers)
    assert final.status_code == 200
    assert final.json()["truncated"] is False
    assert cursors == [{}, {"expenses": "row-1"}]
    assert len(touched) == 1
    assert isinstance(touched[0][1], datetime)


def test_snapshot_continuation_requires_live_server_session(client, auth_token):
    headers = {"Authorization": f"Bearer {auth_token}"}
    response = client.post("/api/v2/sync",
                           json={"changes": [], "snapshot_page": 1},
                           headers=headers)
    assert response.status_code == 409
    assert (response.json()["error"]["code"]
            == "SNAPSHOT_SESSION_EXPIRED")


def test_bootstrap_exposes_only_mobile_safe_settings(client, test_user, auth_token):
    save_settings(test_user, {
        "default_currency": "USD",
        "monthly_budget": 1234.0,
        "ai_api_key_enc": "ciphertext-api",
        "smtp_password_enc": "ciphertext-smtp",
        "gh_token_enc": "ciphertext-github",
        "imap_app_password_enc": "ciphertext-imap",
    })
    response = client.get(
        "/api/v2/bootstrap",
        headers={"Authorization": f"Bearer {auth_token}"})
    assert response.status_code == 200
    settings = response.json()["settings"]
    assert settings["default_currency"] == "USD"
    assert settings["monthly_budget"] == 1234.0
    assert set(settings) == set(api._MOBILE_SETTINGS_KEYS)
    assert not any(key.endswith("_enc") for key in settings)


def test_expired_token_rejected(client, test_user):
    dev_id, code = create_pairing_device(test_user)
    token = complete_pairing(code, "Old Phone")
    from db import Device, get_session
    with get_session() as s:
        dev = s.query(Device).filter(Device.id == dev_id).first()
        dev.token_expires_at = date.today() - timedelta(days=1)
    r = client.post("/api/v2/sync", json={"changes": []},
                    headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED"


def test_reserved_field_names_rejected_via_api(client, auth_token):
    r = client.post("/api/v2/sync",
                    json={"changes": [{"table": "expenses", "id": "e9",
                                       "fields": {"suggest_source": "x"}}]},
                    headers={"Authorization": f"Bearer {auth_token}"})
    assert r.status_code == 200
    body = r.json()
    assert body["failed"] and "unknown field" in body["failed"][0]["error"]
    assert body["applied"] == []


def test_http_mixed_batch_missing_and_malformed_ids_keeps_valid_sibling(client, auth_token):
    missing_id = _expense("missing-id")
    missing_id.pop("id")
    response = client.post(
        "/api/v2/sync",
        json={"changes": [
            missing_id,
            {"table": "dashboards", "id": "not-a-uuid", "fields": {
                "name": "Malformed", "definition_json": {
                    "schema_version": 1, "panels": [],
                },
            }},
            _expense("http-valid", description="Valid sibling"),
        ]},
        headers={"Authorization": f"Bearer {auth_token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["applied"] == [{
        "id": "http-valid", "table": "expenses", "status": "created",
    }]
    assert {(item["id"], item["error"]) for item in body["failed"]} == {
        ("", "unknown table or missing id"),
        ("not-a-uuid", "dashboard id must be a valid UUID"),
    }
