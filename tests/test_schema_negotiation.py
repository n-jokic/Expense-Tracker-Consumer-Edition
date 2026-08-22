"""
Schema-version negotiation tests (Sync v3): legacy clients (no field)
keep working; a wrong schema_version gets 426 Upgrade Required; /health
and /api/v2/bootstrap expose the protocol version.
"""

import pytest
from fastapi.testclient import TestClient

import api
from db import (
    init_db, create_user, delete_user_account, username_exists,
    get_user_by_username, create_pairing_device, complete_pairing,
)
from auth import hash_password
from sync_core import PROTOCOL_VERSION

TEST_USERNAME = "negotiate_test_user"
TEST_EMAIL = "negotiate_test@example.com"


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"), "Neg")
    yield uid
    delete_user_account(uid)


@pytest.fixture()
def client():
    api._pair_attempts.clear()
    with TestClient(api.app) as c:
        yield c
    api._pair_attempts.clear()


@pytest.fixture()
def auth_headers(test_user):
    dev_id, code = create_pairing_device(test_user)
    token = complete_pairing(code, "Neg Phone")
    return {"Authorization": f"Bearer {token}"}


def test_health_exposes_protocol_version(client):
    body = client.get("/health").json()
    assert body["protocol_version"] == PROTOCOL_VERSION


def test_legacy_client_without_field_still_syncs(client, auth_headers):
    r = client.post("/api/v2/sync", json={"since": None, "changes": []},
                    headers=auth_headers)
    assert r.status_code == 200


def test_current_version_accepted(client, auth_headers):
    r = client.post("/api/v2/sync",
                    json={'schema_version': PROTOCOL_VERSION, 'changes': []},
                    headers=auth_headers)
    assert r.status_code == 200


def test_wrong_version_upgrade_required(client, auth_headers):
    r = client.post("/api/v2/sync",
                    json={'schema_version': PROTOCOL_VERSION + 1, 'changes': []},
                    headers=auth_headers)
    assert r.status_code == 426
    detail = r.json()["detail"]
    assert detail["required"] == PROTOCOL_VERSION


def test_bootstrap_carries_version(client, auth_headers):
    r = client.get('/api/v2/bootstrap', headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["protocol_version"] == PROTOCOL_VERSION
