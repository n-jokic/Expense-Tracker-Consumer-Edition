"""
Sync v3 conflict API (mobile Phase 2): phones can LIST unresolved
conflicts and RESOLVE them device-or-server side. Additive surface —
until now only the desktop Settings UI could touch sync_conflicts.
"""

from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import api
from db import (init_db, create_user, delete_user_account, add_expense,
                get_expenses, update_expense, create_pairing_device,
                complete_pairing, username_exists, get_user_by_username,
                get_session, SyncConflict)
from auth import hash_password


@pytest.fixture()
def test_user():
    init_db()
    if username_exists("conf_api_user"):
        delete_user_account(get_user_by_username("conf_api_user")["id"])
    uid = create_user("conf_api_user", "conf@example.com",
                      hash_password("test1234"), "Conf Tester")
    yield uid
    delete_user_account(uid)


@pytest.fixture()
def client():
    with TestClient(api.app) as c:
        yield c


@pytest.fixture()
def auth_token(test_user):
    _dev, code = create_pairing_device(test_user)
    return complete_pairing(code, "Conf Phone")


def _make_conflict(uid) -> str:
    rid = add_expense(uid, {"date": date(2025, 6, 1),
                            "category": "Food & Dining", "subcategory": "",
                            "description": "Lidl", "amount": 5.0,
                            "currency": "EUR", "amount_eur": 5.0,
                            "recurring": False, "notes": "old"})
    update_expense(uid, rid, {"notes": "server edit"})
    server_updated = get_expenses(uid).iloc[0]["updated_at"]
    import sync_core
    sync_core.apply_changes(uid, [{
        "table": "expenses", "id": rid, "fields": {"notes": "phone edit"},
    }], since=server_updated - timedelta(minutes=1))
    conflicts = __import__("db").get_sync_conflicts(uid, resolved=False)
    assert conflicts, "expected a recorded conflict"
    return conflicts[0]["id"]


def test_list_requires_auth(client):
    r = client.get("/api/v2/conflicts")
    assert r.status_code == 401


def test_list_and_resolve_device_choice(client, test_user, auth_token):
    cid = _make_conflict(test_user)
    H = {"Authorization": f"Bearer {auth_token}"}
    r = client.get("/api/v2/conflicts", headers=H)
    assert r.status_code == 200
    body = r.json()["conflicts"]
    assert len(body) == 1 and body[0]["id"] == cid
    assert body[0]["device_value"] == {"notes": "phone edit"}
    rr = client.post(f"/api/v2/conflicts/{cid}/resolve",
                     json={"choice": "device"}, headers=H)
    assert rr.status_code == 200
    assert rr.json()["resolved"] is True and rr.json()["applied"] is True
    row = get_expenses(test_user).iloc[0]
    assert row["notes"] == "phone edit"


def test_resolve_server_choice_keeps_pc_value(client, test_user, auth_token):
    cid = _make_conflict(test_user)
    H = {"Authorization": f"Bearer {auth_token}"}
    rr = client.post(f"/api/v2/conflicts/{cid}/resolve",
                     json={"choice": "server"}, headers=H)
    assert rr.status_code == 200
    assert rr.json()["applied"] is False
    assert get_expenses(test_user).iloc[0]["notes"] == "server edit"


def test_concurrent_resolution_has_one_winner_and_one_record_write(
        client, test_user, auth_token):
    cid = _make_conflict(test_user)
    H = {"Authorization": f"Bearer {auth_token}"}
    def resolve(choice):
        return client.post(f"/api/v2/conflicts/{cid}/resolve",
                            json={"choice": choice}, headers=H)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(resolve, ("server", "device")))
    assert sorted(r.status_code for r in responses) == [200, 409]
    winner = next(r.json() for r in responses if r.status_code == 200)
    assert winner["resolved"] is True
    assert winner["applied"] is (winner["choice"] == "device")
    assert get_expenses(test_user).iloc[0]["notes"] in ("server edit", "phone edit")


def test_invalid_device_value_rolls_back_claim_and_record(client, test_user,
                                                          auth_token):
    cid = _make_conflict(test_user)
    with get_session() as s:
        c = s.query(SyncConflict).filter(SyncConflict.id == cid).first()
        c.device_value = {"amount": -1}
    H = {"Authorization": f"Bearer {auth_token}"}
    r = client.post(f"/api/v2/conflicts/{cid}/resolve",
                    json={"choice": "device"}, headers=H)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONFLICT_RESOLVE_INVALID"
    assert get_expenses(test_user).iloc[0]["notes"] == "server edit"
    assert any(c["id"] == cid for c in __import__("db").get_sync_conflicts(
        test_user, resolved=False))


def test_resolve_unknown_id_404_and_bad_choice(client, auth_token):
    H = {"Authorization": f"Bearer {auth_token}"}
    r = client.post("/api/v2/conflicts/999999/resolve",
                    json={"choice": "device"}, headers=H)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "CONFLICT_NOT_FOUND"
    r2 = client.post("/api/v2/conflicts/1/resolve",
                     json={"choice": "banana"}, headers=H)
    # Unknown id short-circuits first; a known id with a bad choice would
    # be 422 — either way it must never resolve.
    assert r2.status_code in (404, 422)


def test_cross_user_isolation(client, test_user, auth_token):
    cid = _make_conflict(test_user)
    # Second user + token
    if username_exists("conf_other_user"):
        delete_user_account(get_user_by_username("conf_other_user")["id"])
    uid2 = create_user("conf_other_user", "o@example.com",
                       hash_password("test1234"), "Other")
    try:
        _d2, code2 = create_pairing_device(uid2)
        tok2 = complete_pairing(code2, 'Other Phone')
        H2 = {"Authorization": f"Bearer {tok2}"}
        lst = client.get("/api/v2/conflicts", headers=H2).json()
        assert lst["count"] == 0
        r = client.post(f"/api/v2/conflicts/{cid}/resolve",
                        json={"choice": "device"}, headers=H2)
        assert r.status_code == 404
    finally:
        delete_user_account(uid2)
