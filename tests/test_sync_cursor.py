"""The phone confirms the last cursor it stored (NJO-22).

A lost response must be sent again, and an edit must be compared with the
version the phone had when the user made it, not with the newest cursor.
"""

from datetime import date, datetime, timedelta, timezone
from threading import Event, Thread
from time import sleep

import pytest
from fastapi.testclient import TestClient

import api
import db
from auth import hash_password

NOTHING_STORED = "1970-01-01T00:00:00"


def _fields(**over):
    return {"date": "2026-01-10", "category": "Groceries", "subcategory": "",
            "description": "original", "amount": 5.0, "currency": "EUR",
            "is_deleted": False, **over}


def _pc_expense(uid, **over):
    fields = _fields(**over)
    return db.add_expense(uid, {**fields, "date": date(2026, 1, 10),
                                "amount_eur": fields["amount"]})


class Phone:
    """Keeps only what the phone keeps: its cursor and its known rows."""

    def __init__(self, client, uid):
        _device, code = db.create_pairing_device(uid)
        self.client = client
        self.headers = {"Authorization": f"Bearer {db.complete_pairing(code, 'Phone')}"}
        self.cursor = None
        self.rows = {}

    def edit(self, rid, base=..., **fields):
        return {"table": "expenses", "id": rid, "fields": fields,
                "base": self.cursor if base is ... else base}

    def sync(self, *changes, lost=False):
        response = self.client.post("/api/v2/sync", headers=self.headers, json={
            "schema_version": 4, "since": self.cursor or NOTHING_STORED,
            "changes": list(changes)})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["failed"] == []
        if not lost:
            self.rows.update({r["id"]: r for r in body["snapshot"]["expenses"]})
            self.cursor = body.get("cursor")
        return body


@pytest.fixture()
def user():
    db.init_db()
    name = "sync_cursor_user"
    if db.username_exists(name):
        db.delete_user_account(db.get_user_by_username(name)["id"])
    uid = db.create_user(name, "cursor@example.com", hash_password("test1234"), "C")
    yield uid
    db.delete_user_account(uid)


@pytest.fixture()
def phone(user):
    with TestClient(api.app) as client:
        yield Phone(client, user)


@pytest.mark.parametrize("first_sync", [True, False], ids=["first sync", "later sync"])
def test_rows_of_a_lost_response_are_sent_again(user, phone, first_sync):
    if not first_sync:
        phone.sync()
    rid = _pc_expense(user)
    phone.sync(lost=True)
    phone.sync(lost=True)
    phone.sync()
    assert rid in phone.rows


def test_lost_response_sends_a_deletion_again(user, phone):
    rid = _pc_expense(user)
    phone.sync()
    db.soft_delete_expense(user, rid)
    phone.sync(lost=True)
    phone.sync()
    assert phone.rows[rid]["is_deleted"] is True


def test_confirmed_response_is_not_sent_again(user, phone, monkeypatch):
    # Without the overlap: only rows of the last seconds are sent twice.
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    _pc_expense(user)
    phone.sync()
    assert phone.sync()["snapshot"]["expenses"] == []


def test_stale_edit_after_the_first_500_conflicts(user, phone):
    rid = _pc_expense(user)
    phone.sync()
    queue = [phone.edit(f"cursor-{i}", **_fields()) for i in range(500)]
    queue.append(phone.edit(rid, description="phone"))
    db.update_expense(user, rid, {"description": "PC"})

    phone.sync(*queue[:500])
    result = phone.sync(*queue[500:])
    assert result["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert phone.rows[rid]["description"] == "PC"


DELETED = {"is_deleted": True, "deleted_at": "2026-02-01T10:00:00.000Z"}


@pytest.mark.parametrize("on_pc, on_phone", [
    ({"description": "PC", "amount": 7.0}, {"description": "phone"}),
    ("deleted", {"description": "phone"}),
    ({"description": "PC"}, DELETED),
], ids=["both edited", "deleted on the PC", "deleted on the phone"])
def test_keep_pc_after_a_waiting_edit_shows_the_pc_version(
        user, phone, monkeypatch, on_pc, on_phone):
    """NJO-123: the cursor passes the PC change while the edit waits, because it is
    after the first 500 or was made during that sync. The conflict comes one sync later."""
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    rid = _pc_expense(user)
    phone.sync()
    waiting = phone.edit(rid, **on_phone)
    if on_pc == "deleted":
        db.soft_delete_expense(user, rid)
    else:
        db.update_expense(user, rid, on_pc)
    phone.sync()
    pc_version = phone.rows[rid]
    phone.rows[rid] = {**pc_version, **on_phone}  # it shows the waiting edit on top

    assert phone.sync(waiting)["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert phone.rows[rid] == pc_version
    [conflict] = db.get_sync_conflicts(user)
    db.resolve_sync_conflict_atomic(user, conflict["id"], "server")
    assert phone.sync()["snapshot"]["expenses"] == []
    assert phone.rows[rid] == pc_version


def test_keep_pc_changes_nothing_for_a_second_phone(user, phone, monkeypatch):
    """NJO-123: the first phone gets the row again, but the row does not look changed."""
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    rid = _pc_expense(user)
    phone.sync()
    waiting = phone.edit(rid, description="phone")
    db.update_expense(user, rid, {"description": "PC"})
    phone.sync()
    second = Phone(phone.client, user)
    second.sync()
    offline = second.edit(rid, description="second phone")

    phone.sync(waiting)
    [conflict] = db.get_sync_conflicts(user)
    db.resolve_sync_conflict_atomic(user, conflict["id"], "server")
    assert second.sync()["snapshot"]["expenses"] == []
    assert second.sync(offline)["conflicts"] == []
    phone.sync()
    assert phone.rows[rid]["description"] == "second phone"


def test_the_row_of_a_conflict_can_come_on_a_later_page(user, phone, monkeypatch):
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    old = sorted(_pc_expense(user) for _ in range(4))
    phone.sync()
    waiting = [phone.edit(rid, description="phone") for rid in old[1:]]
    for rid in old[1:]:
        db.update_expense(user, rid, {"description": "PC"})
    phone.sync()
    real = api.sync_core.snapshot_page
    monkeypatch.setattr(api.sync_core, "snapshot_page",
                        lambda *a, **k: real(*a, **{**k, "limit": 2}))
    first = phone.sync(*waiting)
    last = phone.client.post("/api/v2/sync", headers=phone.headers, json={
        "since": NOTHING_STORED, "snapshot_page": 1}).json()
    assert first["truncated"] and not last["truncated"]
    assert [r["id"] for p in (first, last) for r in p["snapshot"]["expenses"]] == old[1:]


def test_stale_edit_after_a_lost_response_conflicts(user, phone):
    rid = _pc_expense(user)
    phone.sync()
    db.update_expense(user, rid, {"description": "PC"})
    phone.sync(lost=True)
    result = phone.sync(phone.edit(rid, description="phone"))
    assert result["conflicts"] == [{"id": rid, "table": "expenses"}]


def test_retried_push_applies_once_without_a_conflict(user, phone):
    rid = _pc_expense(user)
    phone.sync()
    push = [phone.edit(rid, description="phone"),
            phone.edit("cursor-new", **_fields())]
    phone.sync(*push, lost=True)
    result = phone.sync(*push)
    assert result["conflicts"] == []
    assert phone.rows[rid]["description"] == "phone"
    assert len(db.get_expenses(user)) == 2


def test_edit_made_while_its_first_part_conflicted_conflicts_too(user, phone):
    rid = _pc_expense(user)
    phone.sync()
    base = phone.cursor
    db.update_expense(user, rid, {"description": "PC"})
    phone.sync(phone.edit(rid, description="x"))
    # The user typed "y" during that sync. The phone keeps the original base.
    result = phone.sync(phone.edit(rid, base=base, description="y"))
    assert result["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert db.get_expenses(user).iloc[0]["description"] == "PC"
    assert ({c["device_value"]["description"] for c in db.get_sync_conflicts(user)}
            == {"x", "y"})


def test_offline_create_edited_after_a_lost_first_response(user, phone):
    phone.sync(phone.edit("cursor-new", **_fields()), lost=True)
    result = phone.sync(phone.edit("cursor-new", **_fields(description="edited")))
    assert result["conflicts"] == []
    assert phone.rows["cursor-new"]["description"] == "edited"


@pytest.mark.parametrize("base", ["9999-01-01T00:00:00", "not a date", None])
def test_a_wrong_base_cannot_hide_a_conflict(user, phone, base):
    rid = _pc_expense(user)
    phone.sync()
    db.update_expense(user, rid, {"description": "PC"})
    result = phone.sync(phone.edit(rid, base=base, description="phone"))
    assert result["conflicts"] == [{"id": rid, "table": "expenses"}]


def test_a_future_cursor_cannot_skip_rows(user, phone):
    phone.sync()
    rid = _pc_expense(user)
    phone.cursor = "9999-01-01T00:00:00"
    phone.sync()
    assert rid in phone.rows


def test_cursor_is_sent_only_with_the_last_page(user, phone, monkeypatch):
    ids = {_pc_expense(user) for _ in range(3)}
    real = api.sync_core.snapshot_page
    monkeypatch.setattr(api.sync_core, "snapshot_page",
                        lambda *a, **k: real(*a, **{**k, "limit": 2}))
    first = phone.client.post("/api/v2/sync", headers=phone.headers, json={
        "since": NOTHING_STORED}).json()
    last = phone.client.post("/api/v2/sync", headers=phone.headers, json={
        "since": NOTHING_STORED, "snapshot_page": 1}).json()
    assert first["truncated"] and first["cursor"] is None
    assert not last["truncated"] and last["cursor"]
    assert {r["id"] for p in (first, last) for r in p["snapshot"]["expenses"]} == ids


def test_pc_edit_open_during_a_sync_is_not_overwritten(user, phone):
    """NJO-35: the edit is stamped before the cursor but committed after it."""
    rid = _pc_expense(user)
    phone.sync()
    stamped = Event()

    def pc_edit():
        with db.get_session() as session:
            session.get(db.Expense, rid).description = "PC"
            session.flush()
            stamped.set()
            sleep(0.5)

    pc = Thread(target=pc_edit)
    pc.start()
    assert stamped.wait(5)
    phone.sync()
    pc.join()
    # Either the phone has the PC edit now, or its own edit is a conflict.
    seen = phone.rows[rid]["description"]
    result = phone.sync(phone.edit(rid, description="phone"))
    assert seen == "PC" or result["conflicts"] == [{"id": rid, "table": "expenses"}]


def test_row_stamped_shortly_before_the_cursor_is_sent(user, phone):
    """NJO-30: an edit can wait for the database lock after it was stamped."""
    rid = _pc_expense(user)
    phone.sync()
    with db.get_session() as session:
        row = session.get(db.Expense, rid)
        row.description = "PC"
        row.updated_at = datetime.fromisoformat(phone.cursor) - timedelta(seconds=5)
    phone.sync()
    assert phone.rows[rid]["description"] == "PC"


def test_one_complete_sync_after_an_app_update_keeps_the_conflict_check(user, phone, monkeypatch):
    """The updated phone asks for everything once, because its stored rows have
    no notes (NJO-96). Its queued edits still have the cursor of their time."""
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    db.upsert_user_category(user, "Climbing", ["Shoes"])
    quiet = _pc_expense(user, category="Climbing", subcategory="Shoes", notes="Size 42")
    edited = _pc_expense(user, notes="PC only")
    stale = _pc_expense(user, notes="PC only")
    phone.sync()
    queue = [phone.edit(edited, description="phone"), phone.edit(stale, description="phone")]
    db.update_expense(user, stale, {"description": "PC"})

    phone.cursor = None
    body = phone.sync(*queue)
    assert [c["id"] for c in body["conflicts"]] == [stale]
    assert phone.cursor
    rows = {rid: (r["description"], r["category"], r["subcategory"], r["notes"])
            for rid, r in phone.rows.items()}
    assert rows == {quiet: ("original", "Climbing", "Shoes", "Size 42"),
                    edited: ("phone", "Groceries", "", "PC only"),
                    stale: ("PC", "Groceries", "", "PC only")}
    assert phone.sync()["snapshot"]["expenses"] == []


# ── NJO-156: an entry that was deleted on the PC ─────────────────────────────

ROWS = {
    "expenses": (db.Expense, {"date": date(2026, 1, 10), "category": "Groceries",
                              "amount": 5.0, "amount_eur": 5.0}, "description"),
    "income": (db.Income, {"date": date(2026, 1, 10), "actual": 5.0, "actual_eur": 5.0}, "source"),
    "savings": (db.Savings, {"date": date(2026, 1, 10), "deposited": 5.0,
                             "deposited_eur": 5.0}, "goal_name"),
    "savings_accounts": (db.SavingsAccount, {"amount": 5.0, "amount_eur": 5.0}, "goal_name"),
}


def _pc_set(model, rid, **values):
    with db.get_session() as s:
        row = s.get(model, rid)
        for name, value in values.items():
            setattr(row, name, value)


@pytest.mark.parametrize("table", ROWS)
def test_a_waiting_edit_does_not_keep_an_entry_that_the_pc_deleted(user, phone, monkeypatch, table):
    """The PC set the same value before the deletion, so there is no conflict. The
    cursor passed the deletion while the edit waited."""
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    model, values, field = ROWS[table]
    rid = f"deleted-{table}"
    with db.get_session() as s:
        s.add(model(id=rid, user_id=user, currency="EUR", is_deleted=False,
                    **values, **{field: "original"}))
    phone.sync()
    waiting = {**phone.edit(rid, **{field: "same"}), "table": table}
    _pc_set(model, rid, **{field: "same"})
    _pc_set(model, rid, is_deleted=True, deleted_at=datetime(2026, 2, 1))
    phone.sync()  # the phone keeps the entry, with the waiting edit on top

    for _retry in range(2):
        body = phone.sync(waiting, lost=True)
        assert body["conflicts"] == []
        [row] = body["snapshot"][table]
        assert row["id"] == rid and row["is_deleted"] is True
    phone.sync(waiting)
    assert phone.sync()["snapshot"][table] == []  # nothing changed for other phones


@pytest.mark.parametrize("table", ROWS)
def test_an_edit_of_a_deleted_entry_is_a_conflict_also_after_the_cursor(user, phone, monkeypatch, table):
    """The user edits the entry again during the sync that accepted the first edit.
    The base of the second edit is then newer than the deletion."""
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    model, values, field = ROWS[table]
    rid = f"deleted-{table}"
    with db.get_session() as s:
        s.add(model(id=rid, user_id=user, currency="EUR", is_deleted=True,
                    deleted_at=datetime(2026, 2, 1), **values, **{field: "same"}))
    phone.sync()
    phone.sync()
    body = phone.sync({**phone.edit(rid, **{field: "newer"}), "table": table})
    assert body["conflicts"] == [{"id": rid, "table": table}]
    [row] = body["snapshot"][table]
    assert row["id"] == rid and row["is_deleted"] is True and row[field] == "same"
    [conflict] = db.get_sync_conflicts(user)
    assert conflict["server_value"]["is_deleted"] is True


# ── NJO-157: an edit from before the phone had a cursor of this PC ───────────

EARLIER = datetime(2026, 1, 1)


def _old_expense(uid, changed=True):
    """An expense from January. ``changed``: the PC edited it a day after the creation."""
    rid = _pc_expense(uid, description="PC" if changed else "original")
    with db.get_session() as s:
        s.query(db.Expense).filter_by(id=rid).update({
            "created_at": EARLIER, "updated_at": EARLIER + timedelta(days=changed)})
    return rid


@pytest.mark.parametrize("before", [0, 500], ids=["first request", "after the first 500"])
def test_an_edit_without_a_cursor_does_not_replace_a_pc_change(user, phone, before):
    """A phone that was paired again has its old entries, but no cursor."""
    rid = _old_expense(user)
    queue = [phone.edit(f"new-{i}", **_fields()) for i in range(before)]
    queue.append(phone.edit(rid, description="phone"))
    assert all(change["base"] is None for change in queue)
    results = [phone.sync(*queue[i:i + 500]) for i in range(0, len(queue), 500)]
    assert results[-1]["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert phone.rows[rid]["description"] == "PC"
    with db.get_session() as s:
        assert s.get(db.Expense, rid).description == "PC"
        assert s.query(db.Expense).filter_by(user_id=user).count() == before + 1


@pytest.mark.parametrize("before", [0, 500], ids=["first request", "after the first 500"])
def test_an_edit_without_a_cursor_of_an_unchanged_entry_is_no_conflict(user, phone, before):
    """The PC never changed the entry, so the phone edited the version of the PC."""
    rid = _old_expense(user, changed=False)
    queue = [phone.edit(f"new-{i}", **_fields()) for i in range(before)]
    queue.append(phone.edit(rid, description="phone"))
    for _retry in range(2):
        for i in range(0, len(queue), 500):
            assert phone.sync(*queue[i:i + 500], lost=_retry == 0)["conflicts"] == []
    assert phone.rows[rid]["description"] == "phone"


def test_the_queue_of_a_phone_that_was_paired_again_keeps_its_base(user, phone):
    """The edit has the cursor of the old pairing. The new device has none on the PC."""
    changed, unchanged = _pc_expense(user), _pc_expense(user)
    phone.sync()
    queue = [phone.edit(rid, description="phone") for rid in (changed, unchanged)]
    db.update_expense(user, changed, {"description": "PC"})
    again = Phone(phone.client, user)
    assert again.sync(*queue)["conflicts"] == [{"id": changed, "table": "expenses"}]
    assert again.rows[unchanged]["description"] == "phone"


@pytest.mark.parametrize("other_phone", [False, True])
@pytest.mark.parametrize("synced", ["never", "once", "lost once"])
def test_a_base_of_another_pc_does_not_hide_a_pc_change(user, phone, synced, other_phone):
    """This PC got a copy of the data of an old PC and changed the entry. The phone synced
    with the old PC after that, and was then paired with this PC. ``synced``: the edit
    waited during a first sync, for example because it was after the first 500."""
    rid = _old_expense(user)
    if other_phone:
        phone.sync()  # after the change of the PC
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    old_pc = (now - timedelta(hours=1)).isoformat()
    moved = Phone(phone.client, user)
    waiting = moved.edit(rid, base=old_pc, description="phone")
    if synced != "never":
        moved.sync(lost=synced == "lost once")
    assert moved.sync(waiting)["conflicts"] == [{"id": rid, "table": "expenses"}]


def test_an_edit_that_waited_over_a_sync_keeps_its_base(user, phone):
    """An earlier cursor of the same pairing counts too: the PC changed nothing since."""
    rid = _old_expense(user)
    phone.sync()
    waiting = phone.edit(rid, description="phone")
    phone.sync()
    assert phone.sync(waiting)["conflicts"] == []


def test_the_last_cursor_of_the_old_pairing_still_counts(user, phone):
    """The phone knows the change of the PC, so its edit is no conflict."""
    rid = _old_expense(user)
    phone.sync()
    waiting = phone.edit(rid, description="phone")
    again = Phone(phone.client, user)
    again.sync()
    assert again.sync(waiting)["conflicts"] == []


@pytest.mark.parametrize("changed", [True, False])
def test_a_base_that_this_pc_cannot_know_counts_as_none(user, phone, changed):
    """No phone synced with this PC before."""
    rid = _old_expense(user, changed)
    body = phone.sync(phone.edit(rid, base="9999-01-01T00:00:00", description="phone"))
    assert body["conflicts"] == ([{"id": rid, "table": "expenses"}] if changed else [])


def test_a_phone_app_without_cursors_syncs_as_before(user, phone):
    """It sends no cursor at all, so the PC uses the time of its last sync."""
    rid = _old_expense(user)
    headers = phone.headers

    def sync(*changes):
        return phone.client.post("/api/v2/sync", headers=headers, json={
            "since": None, "changes": list(changes)}).json()
    sync()
    edit = {"table": "expenses", "id": rid, "fields": {"description": "phone"}}
    assert sync(edit)["conflicts"] == []
    db.update_expense(user, rid, {"description": "PC again"})
    assert sync(edit)["conflicts"] == [{"id": rid, "table": "expenses"}]


# ── NJO-168: an edit made during the sync that accepted the first part ───────

def _edit_during(phone, rid, sent, **typed):
    """The phone sends ``sent``, and the user edits the entry again during that sync.
    Returns the queued rest, as Outbox.ack leaves it."""
    base = phone.cursor
    body = phone.sync(phone.edit(rid, **sent))
    [applied] = body["applied"]
    # An app from before NJO-168 uses the new cursor. None means: keep the old base.
    new_base = applied.get("base", body["cursor"]) or base
    return phone.edit(rid, base=new_base, **sent, **typed)


@pytest.mark.parametrize("on_pc", [{"description": "PC"}, {"notes": "x"}, {}],
                         ids=["another field", "the same value", "nothing"])
def test_an_edit_during_the_retry_does_not_replace_a_pc_change(user, phone, on_pc):
    rid = _old_expense(user, changed=False)
    phone.sync()
    sleep(0.05)  # the clock of Windows can stand still for 16 ms
    phone.sync(phone.edit(rid, notes="x"), lost=True)
    if on_pc:
        db.update_expense(user, rid, on_pc)
    rest = _edit_during(phone, rid, {"notes": "x"}, description="phone")
    # The PC cannot tell the first edit of the phone from an edit of the PC, so this is a
    # conflict also if the PC changed nothing (rule 8).
    assert phone.sync(rest)["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert phone.rows[rid]["description"] == on_pc.get("description", "original")


@pytest.mark.parametrize("notes", ["x", ""], ids=["new value", "same value"])
def test_an_edit_during_a_normal_sync_is_no_conflict(user, phone, notes):
    rid = _old_expense(user)
    _pc_set(db.Expense, rid, notes="", updated_at=EARLIER + timedelta(days=1))
    phone.sync()
    rest = _edit_during(phone, rid, {"notes": notes}, description="phone")
    assert phone.sync(rest)["conflicts"] == []
    assert phone.rows[rid]["description"] == "phone"


def test_a_pc_change_after_the_first_part_of_a_long_sync_is_a_conflict(user, phone, monkeypatch):
    """The PC changes the entry after it accepted the first part, but before the cursor."""
    rid = _old_expense(user, changed=False)
    phone.sync()
    real = api.sync_core.start_device_snapshot

    def later(device):
        sleep(0.05)
        db.update_expense(user, rid, {"description": "PC"})
        return real(device)
    monkeypatch.setattr(api.sync_core, "start_device_snapshot", later)
    rest = _edit_during(phone, rid, {"notes": "x"}, description="phone")
    monkeypatch.setattr(api.sync_core, "start_device_snapshot", real)
    assert phone.sync(rest)["conflicts"] == [{"id": rid, "table": "expenses"}]


@pytest.mark.parametrize("paired_before", [True, False])
@pytest.mark.parametrize("changed", [True, False])
def test_a_new_entry_edited_during_the_retry(user, phone, paired_before, changed):
    if paired_before:
        phone.sync()
    phone.sync(phone.edit("new", **_fields()), lost=True)
    if changed:
        later = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(seconds=2)
        _pc_set(db.Expense, "new", notes="PC", updated_at=later)
    rest = _edit_during(phone, "new", _fields(), notes="phone")
    assert phone.sync(rest)["conflicts"] == (
        [{"id": "new", "table": "expenses"}] if changed else [])
    assert len(db.get_expenses(user)) == 1


# ── NJO-171: a phone that moves between two PCs with a copy of the same data ─

def _moved_phone(user, client, way):
    """This PC has a copy of the data. The phone synced with the old PC until ``base``, and
    made an edit there. Returns the phone and that ``base``."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    moved = Phone(client, user)
    if way == "copied pairing":  # the copy has the device too, so no new code is needed
        moved.sync()
    with db.get_session() as s:  # the code, and the copied sync, are older than the last edit
        [device] = s.query(db.Device).filter_by(user_id=user)
        device.created_at = now - timedelta(hours=3)
        if way == "copied pairing":
            device.last_sync_at = now - timedelta(hours=2)
    ahead = way == "clock ahead"
    return moved, (now + timedelta(minutes=5 if ahead else -5)).isoformat()


@pytest.mark.parametrize("way", ["early code", "copied pairing", "clock ahead"])
@pytest.mark.parametrize("synced", [False, True], ids=["first sync", "later sync"])
def test_an_edit_from_another_pc_does_not_replace_a_pc_change(user, phone, way, synced):
    """``synced``: the edit waited during the first sync with this PC, for example because
    the user made it during that sync."""
    db.revoke_device(user, db.get_devices(user)[0]["id"])
    rid = _old_expense(user, changed=False)
    moved, base = _moved_phone(user, phone.client, way)
    an_hour_ago = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
    _pc_set(db.Expense, rid, description="PC", updated_at=an_hour_ago)
    waiting = moved.edit(rid, base=base, description="phone")
    moved.cursor = base
    if synced:
        moved.sync()
    assert moved.sync(waiting)["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert moved.rows[rid]["description"] == "PC"


@pytest.mark.parametrize("synced", ["before that time", "after that time"])
def test_a_phone_moved_with_the_data_of_a_pc_whose_clock_ran_ahead(
        user, phone, synced, monkeypatch):
    """The copied cursor is later than the change that this PC makes, so it proves nothing
    (NJO-177). The app can also be synced only when the clock has passed the cursor."""
    rid = _old_expense(user)
    other = _old_expense(user)
    phone.sync()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ahead = now + timedelta(minutes=5)
    [device] = db.get_devices(user)
    monkeypatch.setattr(db, "_MIGRATED", False)  # the app is not started yet on the new PC
    _pc_set(db.Device, device["id"], last_sync_at=ahead, issued_cursors=ahead.isoformat())
    phone.cursor = ahead.isoformat()
    waiting = phone.edit(rid, description="phone")

    db.init_db()
    db.update_expense(user, rid, {"description": "PC"})
    db.update_expense(user, other, {"description": "PC"})
    if synced == "after that time":
        monkeypatch.setattr(db, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(minutes=9))
    assert phone.sync(waiting)["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert phone.rows[rid]["description"] == phone.rows[other]["description"] == "PC"
    # From now on the phone has a cursor of this PC, and its edits are accepted.
    assert phone.sync(phone.edit(other, description="phone"))["conflicts"] == []


@pytest.mark.parametrize("synced", ["before that time", "after that time"])
def test_a_change_after_the_clock_of_this_pc_was_corrected(user, phone, synced, monkeypatch):
    """The app was not started again. The phone syncs before or after the old, wrong time
    (NJO-186)."""
    rid = _old_expense(user)
    other = _old_expense(user)
    with monkeypatch.context() as ahead:
        ahead.setattr(db, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(minutes=5))
        phone.sync()
    db.update_expense(user, rid, {"description": "PC"})
    db.update_expense(user, other, {"description": "PC"})
    waiting = phone.edit(rid, description="phone")
    if synced == "after that time":
        monkeypatch.setattr(db, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(minutes=9))
    assert phone.sync(waiting)["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert phone.rows[rid]["description"] == phone.rows[other]["description"] == "PC"
    # From now on the phone has a new cursor, and its edits are accepted.
    assert phone.sync(phone.edit(other, description="phone"))["conflicts"] == []


@pytest.mark.parametrize("initialized", [True, False], ids=["warm", "cold"])
def test_sync_without_a_valid_token_does_not_prune_device_cursors(
        user, phone, monkeypatch, initialized):
    with monkeypatch.context() as ahead:
        ahead.setattr(db, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(minutes=5))
        phone.sync()
    [device] = db.get_devices(user)
    future = device["last_sync_at"]
    monkeypatch.setattr(db, "_MIGRATED", initialized)

    denied = phone.client.post("/api/v2/sync", headers={"Authorization": "Bearer invalid"},
                               json={"schema_version": 4, "changes": []})
    assert denied.status_code == 401, denied.text
    assert denied.json()["error"]["code"] == "UNAUTHORIZED"
    [device] = db.get_devices(user)
    assert device["last_sync_at"] == future


def test_legacy_sync_uses_the_cursor_after_clock_repair(user, phone, monkeypatch):
    rid = _pc_expense(user)
    with monkeypatch.context() as ahead:
        ahead.setattr(db, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(minutes=5))
        phone.sync()
    future = phone.cursor

    # Older phones omit both since and the per-entry base.
    response = phone.client.post("/api/v2/sync", headers=phone.headers,
                                 json={"schema_version": 4, "changes": []})
    assert response.status_code == 200, response.text
    packet = response.json()
    assert rid in {row["id"] for row in packet["snapshot"]["expenses"]}
    assert datetime.fromisoformat(packet["cursor"]) < datetime.fromisoformat(future)


def test_a_conflict_with_a_row_from_a_clock_that_ran_ahead_sends_the_row(user, phone):
    """Otherwise the phone keeps its own version after "Keep PC"."""
    rid = _old_expense(user)
    phone.sync()
    later = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=3)
    _pc_set(db.Expense, rid, description="old PC", updated_at=later)
    phone.rows[rid] = {**phone.rows[rid], "description": "phone"}
    result = phone.sync(phone.edit(rid, description="phone"))
    assert result["conflicts"] == [{"id": rid, "table": "expenses"}]
    assert phone.rows[rid]["description"] == "old PC"


def test_a_change_older_than_the_creation_on_a_pc_with_a_clock_ahead_is_seen(user, phone):
    """The old PC created the entry, its clock is ahead, and this PC changed the copy."""
    rid = _pc_expense(user, description="PC")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    _pc_set(db.Expense, rid, created_at=now + timedelta(minutes=5), updated_at=now)
    base = (now + timedelta(minutes=6)).isoformat()
    result = phone.sync(phone.edit(rid, base=base, description="phone"))
    assert result["conflicts"] == [{"id": rid, "table": "expenses"}]


def test_an_edit_during_the_first_sync_of_an_entry_from_a_pc_with_a_clock_ahead(user, phone):
    """This PC changed nothing, so the second edit is no conflict."""
    rid = _pc_expense(user)
    later = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=5)
    _pc_set(db.Expense, rid, created_at=later, updated_at=later)
    phone.cursor = (later + timedelta(minutes=1)).isoformat()
    rest = _edit_during(phone, rid, {"notes": "x"}, description="phone")
    assert phone.sync(rest)["conflicts"] == []


def test_a_phone_that_comes_back_from_another_pc_gets_every_row_again(user, phone, monkeypatch):
    """It shows the rows of the other PC, although this PC did not change its own."""
    monkeypatch.setattr(api.sync_core, "SNAPSHOT_OVERLAP", timedelta(0))
    rid = _old_expense(user)
    phone.sync()
    phone.rows[rid] = {**phone.rows[rid], "description": "other PC"}
    phone.cursor = (datetime.now(timezone.utc).replace(tzinfo=None)).isoformat()
    phone.sync()
    assert phone.rows[rid]["description"] == "PC"


@pytest.mark.parametrize("issued", [None, "2026-01-01T00:00:00"], ids=["update", "update again"])
def test_the_last_cursor_from_before_the_update_still_counts(user, phone, issued):
    """The column is new, or an older PC version, which does not write it, ran in between."""
    rid = _old_expense(user)
    phone.sync()
    [device] = db.get_devices(user)
    _pc_set(db.Device, device["id"], issued_cursors=issued)
    waiting = phone.edit(rid, description="phone")
    phone.sync()
    assert phone.sync(waiting)["conflicts"] == []


def test_an_edit_that_waited_over_very_many_syncs_is_a_conflict(user, phone, monkeypatch):
    """The PC keeps a limited number of cursors. Both versions stay."""
    monkeypatch.setattr(db, "CURSORS_KEPT", 3)
    rid = _old_expense(user)
    phone.sync()
    waiting = phone.edit(rid, description="phone")
    for _sync in range(3):
        phone.sync()
    assert phone.sync(waiting)["conflicts"] == [{"id": rid, "table": "expenses"}]
    [device] = db.get_devices(user)
    with db.get_session() as s:
        assert len(s.get(db.Device, device["id"]).issued_cursors.split()) == 3


def test_an_edit_during_the_last_sync_before_a_new_pairing(user, phone):
    """Its base is the time of the accepted first part, not a cursor (NJO-168)."""
    rid = _old_expense(user)
    phone.sync()
    rest = _edit_during(phone, rid, {"notes": "x"}, description="phone")
    again = Phone(phone.client, user)
    assert again.sync(rest)["conflicts"] == []
    db.update_expense(user, rid, {"description": "PC"})
    assert again.sync({**rest, "fields": {"description": "phone 2"}})["conflicts"] == [
        {"id": rid, "table": "expenses"}]
