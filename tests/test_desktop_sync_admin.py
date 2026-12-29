"""NJO-14 — paired phones and sync conflicts in the desktop Settings page."""

import json

import pytest

import db
from desktop_client import code, signed_in


def conflict_on(desktop, device_value, **expense):
    record = desktop.expense(**expense)
    conflict_id = db.add_sync_conflict(desktop.user_id, "expenses", record,
                                       device_value, {"description": "Shop"})
    return record, conflict_id


def resolve(desktop, conflict_id, choice, **kwargs):
    rev = desktop.get("/sync")["conflicts"][0]["revision"]
    return desktop.post(f"/sync/conflicts/{conflict_id}/resolve",
                        {"choice": choice}, **{"rev": rev, **kwargs})


def stored(desktop, record):
    return db.get_expenses(desktop.user_id).set_index("id").loc[record]


def test_pair_list_and_revoke_a_phone(desktop):
    pairing = desktop.post("/sync/pairing-codes").json()
    payload = json.loads(pairing["payload"])
    assert payload["code"] == pairing["code"] and payload["url"].startswith("https://")
    assert len(payload["cert"]) == 64
    assert {len(row) for row in pairing["qr"]} == {len(pairing["qr"])}
    assert desktop.get("/sync")["devices"] == []  # not paired yet

    token = db.complete_pairing(pairing["code"], "My phone")
    device = desktop.get("/sync")["devices"][0]
    assert device["name"] == "My phone" and device["last_sync_at"] is None
    path = f"/sync/devices/{device['id']}/revoke"
    first = desktop.post(path, key="k1")
    assert first.status_code == 200, first.text
    assert desktop.post(path, key="k1").json() == first.json()
    assert db.device_by_token(token) is None
    assert code(desktop.post(path)) == (404, "DEVICE_NOT_FOUND")


def test_another_user_cannot_touch_the_phone_or_the_conflict(desktop):
    db.complete_pairing(db.create_pairing_device(desktop.user_id)[1], "My phone")
    device = desktop.get("/sync")["devices"][0]["id"]
    _record, conflict_id = conflict_on(desktop, {"description": "Phone"})
    rev = desktop.get("/sync")["conflicts"][0]["revision"]
    with signed_in("desktop_sync_other") as other:
        assert other.get("/sync") == {"devices": [], "conflicts": [], "conflict_count": 0}
        assert other.post(f"/sync/devices/{device}/revoke").status_code == 404
        assert code(other.post(f"/sync/conflicts/{conflict_id}/resolve",
                               {"choice": "device"}, rev=rev)) == (404, "CONFLICT_NOT_FOUND")
    assert len(desktop.get("/sync")["devices"]) == 1


@pytest.mark.parametrize("choice, expected", [("device", "Phone"), ("server", "Shop")])
def test_resolve_a_conflict(desktop, choice, expected):
    record, conflict_id = conflict_on(desktop, {"description": "Phone", "notes": "",
                                                "category": "Groceries"})
    shown = desktop.get("/sync")["conflicts"][0]
    assert shown["title"] == "Shop"
    assert {"name": "description", "device": "Phone", "server": "Shop"} in shown["fields"]
    assert "category" not in [f["name"] for f in shown["fields"]]  # equal values

    before = db.get_data_revision(desktop.user_id)
    first = resolve(desktop, conflict_id, choice, rev=shown["revision"], key="k1")
    assert first.status_code == 200, first.text
    assert first.json()["revision"] == db.get_data_revision(desktop.user_id) == before + 1
    assert stored(desktop, record)["description"] == expected
    again = desktop.post(f"/sync/conflicts/{conflict_id}/resolve",
                         {"choice": choice}, rev=shown["revision"], key="k1")
    assert again.json() == first.json()
    assert desktop.get("/sync")["conflict_count"] == 0


def test_a_change_after_the_list_was_read_stops_the_resolve(desktop):
    record, conflict_id = conflict_on(desktop, {"description": "Phone"})
    path = f"/sync/conflicts/{conflict_id}/resolve"
    old = desktop.get("/sync")["conflicts"][0]["revision"]
    db.update_expense(desktop.user_id, record, {"description": "Edited later"})
    assert desktop.get("/sync")["conflicts"][0]["fields"][0]["server"] == "Edited later"
    assert code(desktop.post(path, {"choice": "device"})) == (428, "CONFLICT_REVISION_REQUIRED")
    assert code(desktop.post(path, {"choice": "device"}, rev=old)) == (
        409, "CONFLICT_REVISION_CONFLICT")
    assert stored(desktop, record)["description"] == "Edited later"


@pytest.mark.parametrize("device_value, deleted", [
    ({"amount": -5}, False),
    ({"description": "Phone"}, True),
])
def test_a_phone_version_that_cannot_be_applied_stays_open(desktop, device_value, deleted):
    record, conflict_id = conflict_on(desktop, device_value)
    if deleted:
        with db.get_session() as session:
            session.delete(session.get(db.Expense, record))
        assert desktop.get("/sync")["conflicts"][0]["record_exists"] is False
    assert code(resolve(desktop, conflict_id, "device")) == (422, "MUTATION_REJECTED")
    assert desktop.get("/sync")["conflict_count"] == 1
    assert resolve(desktop, conflict_id, "server").status_code == 200


def test_a_record_in_the_trash_is_marked_and_stays_there(desktop):
    record, conflict_id = conflict_on(desktop, {"description": "Phone"})
    assert desktop.get("/sync")["conflicts"][0]["in_trash"] is False
    db.soft_delete_expense(desktop.user_id, record)
    assert desktop.get("/sync")["conflicts"][0]["in_trash"] is True
    assert resolve(desktop, conflict_id, "device").status_code == 200
    with db.get_session() as session:
        assert session.get(db.Expense, record).is_deleted


def test_writes_need_the_csrf_token(desktop):
    _record, conflict_id = conflict_on(desktop, {"description": "Phone"})
    desktop.csrf = "wrong"
    assert code(desktop.post("/sync/pairing-codes")) == (403, "CSRF_INVALID")
    assert code(resolve(desktop, conflict_id, "device")) == (403, "CSRF_INVALID")
