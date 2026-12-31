"""
sync_matrix_fixtures.py -- record one conversation of two phones with the
real sync API into protocol/golden/sync_matrix.json.

Each step holds the exact request and response. The phone client replays the
file in mobile/core/test/sync.matrix.test.ts: it must build the same requests
and must reach the same rows. Timestamps and generated ids become tokens.

--check exits 0 iff the committed file matches regeneration.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = ROOT / 'data' / '_golden_tmp' / 'sync_matrix'
_TMP.mkdir(parents=True, exist_ok=True)
os.environ['EXPENSE_TRACKER_DATA_DIR'] = str(_TMP)
os.environ['DB_PATH'] = str(_TMP / 'sync_matrix.db')
os.environ['BACKUP_DIR'] = str(_TMP / 'backups')
os.environ['EXPENSE_TRACKER_DB_KEY'] = (
    "4e6f5a7c9b1d3e5f7a9c1b3d5f7e9a1c3b5d7f9e1a3c5b7d9f1e3a5c7b9d1f3e"
)

OUT = ROOT / 'protocol' / 'golden' / 'sync_matrix.json'
NOTHING_STORED = "1970-01-01T00:00:00"
FUTURE = {"x_tag": {"label": "later version", "weights": [1, 2.5, None]}}
CREATE = {"date": "2026-01-10", "category": "Groceries", "subcategory": "",
          "description": "Shop", "amount": 12.5, "currency": "EUR",
          "amount_eur": 12.5, "is_deleted": False, **FUTURE}


def build_document() -> dict:
    from fastapi.testclient import TestClient
    import db
    import sync_core
    from api import app
    # Off here: otherwise the speed of the machine decides which rows are sent.
    sync_core.SNAPSHOT_OVERLAP = timedelta(0)
    db.init_db()
    if db.username_exists("sync_matrix"):
        db.delete_user_account(db.get_user_by_username("sync_matrix")["id"])
    uid = db.create_user("sync_matrix", "matrix@example.com", "x", "M")
    tokens, cursors, steps = {}, {}, []

    def scrub(value, key=""):
        if isinstance(value, dict):
            if value.get("status") == "updated" and value["base"]:
                value = {**value, "base": "<ts>"}  # the time of the edit, not a cursor
            return {k: scrub(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [scrub(v, key) for v in value]
        if key in ("cursor", "since", "base") and value not in (None, NOTHING_STORED, "<ts>"):
            return tokens.setdefault(value, f"<cursor {len(tokens) + 1}>")
        if key in ("created_at", "updated_at"):
            return "<ts>"
        if key == "deleted_at" and value and not value.startswith("2026-02-01"):
            return "<ts>"  # a deletion on the PC, at the current time
        if key == "user_id":
            return "<uid>"
        return value

    with TestClient(app) as client:
        headers = {}
        for phone in ("A", "B"):
            _device, code = db.create_pairing_device(uid)
            headers[phone] = {"Authorization": f"Bearer {db.complete_pairing(code, phone)}"}

        def sync(name, phone, fields=None, *, rid="m-1", lost=False, version=4, base=...):
            """One sync of a phone that stores the cursor unless `lost`."""
            cursor = cursors.get(phone)
            change = {"table": "expenses", "id": rid, "fields": fields}
            base = cursor if base is ... else base
            if base:
                change["base"] = base
            request = {"since": cursor or NOTHING_STORED, "schema_version": version,
                       "changes": [change] if fields else [], "snapshot_page": 0}
            response = client.post("/api/v2/sync", json=request, headers=headers[phone])
            body = response.json()
            steps.append(scrub({"name": name, "phone": phone, "lost": lost, "request": request,
                                "status": response.status_code, "response": body}))
            if not lost and response.status_code == 200:
                cursors[phone] = body["cursor"]

        sync("v3 phone is rejected", "A", CREATE, version=3)
        sync("offline create, response lost", "A", CREATE, lost=True)
        sync("retry creates no duplicate", "A", CREATE)
        sync("first sync of phone B", "B")
        base = cursors["B"]
        sync("phone A edits", "A", {"description": "From A", "x_tag": {"label": "A"}})
        sync("stale edit conflicts", "B", {"description": "From B", "x_tag": {"label": "B"}})
        sync("repeated stale edit adds no second conflict", "B",
             {"description": "From B", "x_tag": {"label": "B"}}, base=base)
        conflicts = client.get("/api/v2/conflicts", headers=headers["B"]).json()["conflicts"]
        client.post(f"/api/v2/conflicts/{conflicts[0]['id']}/resolve",
                    headers=headers["B"], json={"choice": "device"})
        sync("phone B receives the resolution", "B")
        sync("phone A receives the resolution", "A")
        sync("a protected name is rejected", "A", {"revision": 1})
        db.update_expense(uid, "m-1", {"notes": "PC note"})
        sync("PC edit reaches phone A", "A")
        # The user of phone B edits the notes during this sync, so the edit waits
        # while the cursor passes the PC edit (NJO-123).
        base = cursors["B"]
        sync("PC edit reaches phone B during an edit", "B")
        sync("waiting edit conflicts", "B", {"notes": "B note"}, base=base)
        [waiting] = client.get("/api/v2/conflicts", headers=headers["B"]).json()["conflicts"]
        client.post(f"/api/v2/conflicts/{waiting['id']}/resolve",
                    headers=headers["B"], json={"choice": "server"})
        sync("phone B after Keep PC", "B")
        deletion = {"is_deleted": True, "deleted_at": "2026-02-01T10:00:00.000Z"}
        sync("deletion, response lost", "A", deletion, lost=True)
        sync("repeated deletion", "A", deletion)
        sync("tombstone reaches phone B", "B")
        sync("nothing left for phone A", "A")
        sync("nothing left for phone B", "B")
        # The PC gives the entry the value that phone B is typing, and deletes it (NJO-156).
        sync("second entry", "A", CREATE, rid="m-2")
        sync("second entry reaches phone B", "B")
        db.update_expense(uid, "m-2", {"notes": "Same"})
        db.soft_delete_expense(uid, "m-2")
        base = cursors["B"]
        sync("PC deletion reaches phone B during an edit", "B")
        sync("waiting edit of a deleted entry", "B", {"notes": "Same"}, rid="m-2", base=base)
        sync("PC deletion reaches phone A", "A")
        # The PC accepts the edit, but the phone does not hear it. The user edits the entry
        # again during the next sync, after a change on the PC (NJO-168).
        sync("third entry", "A", CREATE, rid="m-3")
        base = cursors["A"]
        time.sleep(0.05)  # the clock of Windows can stand still for 16 ms
        sync("third entry edited, response lost", "A", {"notes": "A note"}, rid="m-3", lost=True)
        db.update_expense(uid, "m-3", {"description": "From the PC"})
        sync("retry during another edit", "A", {"notes": "A note"}, rid="m-3")
        sync("the other edit conflicts", "A", {"description": "From A", "notes": "A note"},
             rid="m-3", base=base)
        sync("last deletion", "A", deletion, rid="m-3")
    db.delete_user_account(uid)
    for conflict in conflicts:
        conflict.update(id="<id>", revision="<revision>")
    return {"meta": {"source": "api.py /api/v2/sync + /api/v2/conflicts"},
            "conflicts": scrub(conflicts), "steps": steps}


def main() -> None:
    got = json.dumps(build_document(), sort_keys=True, indent=2) + '\n'
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        sys.exit(0 if got == want else 1)
    OUT.write_text(got, encoding='utf-8', newline='\n')
    print(f'WROTE {OUT.relative_to(ROOT)}')


if __name__ == "__main__":
    main()
