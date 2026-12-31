"""
recurring_fixtures.py -- pin recurring board dedup + due status for TS.

Covers _unlogged_templates (rec_template_id hit, recurring-flagged
legacy fallback, manual-row exclusion, start_month gating) and the
due-status labels incl. month-length clamping (due_day=31 in June).

"board" holds synced rows of a real database and the states that the Plan
page of the PC (services/recurring_commands.list_recurring) gives them on
several days. The phone must give the same states from the same rows.
"""
from __future__ import annotations

import json
import os  # noqa: E402
import sys  # noqa: E402
from datetime import date  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = ROOT / 'data' / '_golden_tmp' / 'rec_probe'
_TMP.mkdir(parents=True, exist_ok=True)
os.environ['EXPENSE_TRACKER_DATA_DIR'] = str(_TMP)
os.environ['DB_PATH'] = str(_TMP / 'recurring_fixture.db')
os.environ['BACKUP_DIR'] = str(_TMP / 'backups')
os.environ['EXPENSE_TRACKER_DB_KEY'] = (
    "4e6f5a7c9b1d3e5f7a9c1b3d5f7e9a1c3b5d7f9e1a3c5b7d9f1e3a5c7b9d1f3e"
)

import pandas as pd  # noqa: E402

from domain.periods import due_date_for, filter_started_templates
from notifications import _unlogged_templates

OUT = ROOT / 'protocol' / 'golden' / 'recurring.json'

TODAY = date(2026, 6, 15)

# id, category, description, amount_eur, active, start_month, due_day, sort_order
RECUR = [
    ("r1", "Housing", "Rent", 900.0, True, "", 1, 1),
    ("r2", "Subscriptions", "Netflix", 12.0, True, "", 20, 2),
    ("r3", "Utilities", "Power", 80.0, True, "", None, 3),
    ("r4", "Subscriptions", "Gym", 30.0, True, "2026-09-01", 5, 4),   # future
    ("r5", "Insurance", "Car", 60.0, False, "", 10, 5),               # inactive
    ("r6", "Phone", "Mobile", 25.0, True, "", 31, 0),                 # clamp to 30
]

# date, rec_template_id, description, amount_eur, recurring
EXPENSES = [
    ("2026-06-01", "r1", "Rent", 900.0, True),            # id match
    ("2026-06-03", None, "netflix", 12.0, True),          # legacy fallback hit
    ("2026-06-04", None, "Power", 80.0, False),           # NOT flagged -> ignored
    ("2025-06-05", "r6", "Mobile", 25.0, True),           # wrong month
]


# id, description, amount, currency, amount_eur, due_day, start_month, active, is_deleted
BOARD_BILLS = [
    ("b-rent", "Rent", 900.0, "EUR", 900.0, 1, None, True, False),
    ("b-end", "Insurance", 60.0, "EUR", 60.0, 31, None, True, False),
    ("b-usd", "Hosting", 10.0, "USD", 8.0, 15, "", True, False),
    ("b-any", "Water", 20.0, "EUR", 20.0, None, None, True, False),
    ("b-later", "Gym", 30.0, "EUR", 30.0, 29, "2028-02", True, False),
    ("b-removed", "Old phone", 25.0, "EUR", 25.0, 10, None, False, False),
    ("b-deleted", "Magazine", 5.0, "EUR", 5.0, 10, None, True, True),
    ("b-year", "Domain", 10.0, "EUR", 10.0, 5, None, True, False),
    ("b-quarter", "Paper", 5.5, "USD", 4.4, None, "2026-12", True, False),
    ("b-notes", "Power", 80.0, "EUR", 80.0, 20, None, True, False),
]

# A bill with an average has nothing to log (domain.periods.AVERAGE_NOTE).
BOARD_NOTES = {
    "b-year": "Average of 120.00 EUR each year.",
    "b-quarter": "mine Average of 16.50 USD every 3 months. More",
    "b-notes": "Average of the last year, about 80.00 EUR each month.",
}

# id, date, description, amount_eur, rec_template_id, recurring, is_deleted
BOARD_EXPENSES = [
    ("x-1", "2026-06-01", "Rent June", 950.0, "b-rent", True, False),
    ("x-2", "2026-06-10", " insurance ", 60.0, None, True, False),   # before links existed
    ("x-3", "2026-06-10", "Water", 20.0, None, False, False),        # typed by hand
    ("x-4", "2026-06-15", "Hosting", 8.0, "b-usd", True, True),      # deleted: open again
    ("x-5", "2026-05-31", "Water", 20.0, "b-any", True, False),      # another month
    ("x-6", "2028-02-29", "Insurance", 60.0, "b-end", True, False),
    ("x-7", "2028-02-01", "Gym", 30.0, "b-later", True, False),
    ("x-8", "2026-06-05", "Magazine", 5.0, "b-deleted", True, False),
    ("x-9", "2026-12-05", "Domain", 10.0, "b-year", True, False),    # an average, logged
]

BOARD_DAYS = ["2026-06-15", "2026-06-16", "2026-06-30", "2026-12-31", "2027-02-28",
              "2028-01-31", "2028-02-28", "2028-02-29", "2028-03-01"]


def build_board() -> dict:
    import db
    from services.recurring_commands import list_recurring
    from sync_core import snapshot
    db.init_db()
    if db.username_exists("rec_fx_user"):
        db.delete_user_account(db.get_user_by_username("rec_fx_user")["id"])
    uid = db.create_user("rec_fx_user", "recfx@example.com", "x", "FX")
    with db.get_session() as s:
        for rid, text, amount, currency, eur, due_day, start, active, deleted in BOARD_BILLS:
            s.add(db.Recurring(id=rid, user_id=uid, category="Housing & Utilities",
                               description=text, amount=amount, currency=currency,
                               amount_eur=eur, due_day=due_day, start_month=start,
                               notes=BOARD_NOTES.get(rid, ""), active=active, is_deleted=deleted))
        for eid, day, text, eur, link, flagged, deleted in BOARD_EXPENSES:
            s.add(db.Expense(id=eid, user_id=uid, date=date.fromisoformat(day),
                             category="Housing & Utilities", subcategory="",
                             description=text, amount=eur, currency="EUR",
                             amount_eur=eur, rec_template_id=link,
                             recurring=flagged, is_deleted=deleted))
    rows, _truncated = snapshot(uid)
    days = {day: {item["id"]: [item["state"], item["due_date"] and item["due_date"].isoformat()]
                  for item in list_recurring(uid, date.fromisoformat(day))["items"]}
            for day in BOARD_DAYS}
    db.delete_user_account(uid)
    volatile = ("user_id", "created_at", "updated_at")
    return {"days": days, "snapshot": {
        table: [{k: v for k, v in row.items() if k not in volatile} for row in rows[table]]
        for table in ("expenses", "recurring")}}


def build_document() -> dict:
    rdf = pd.DataFrame(RECUR, columns=['id', 'category', 'description',
                                       'amount_eur', 'active', 'start_month',
                                       'due_day', 'sort_order'])
    edf = pd.DataFrame(EXPENSES, columns=['date', 'rec_template_id',
                                          'description', 'amount_eur', 'recurring'])
    edf['date'] = pd.to_datetime(edf['date'])
    unlogged = _unlogged_templates(rdf, edf, TODAY)
    unlogged_ids = sorted(str(r["id"]) for r in unlogged)
    started = filter_started_templates(rdf[rdf['active'] == True], TODAY.year, TODAY.month)  # noqa: E712
    started_ids = sorted(str(r["id"]) for _, r in started.iterrows())
    due_cases = []
    for dd in (1, 15, 31, 0, None):
        if dd is not None and int(dd) > 0:
            ddate = due_date_for(int(dd), TODAY.year, TODAY.month)
            days_left = (ddate - TODAY).days
            status = "overdue" if days_left < 0 else (
                "due today" if not days_left else "due in %dd" % days_left)
        else:
            status = "no due day" if dd is None else "paid this month"
        due_cases.append({"due_day": dd, "status": status,
                          "clamped_iso": ddate.isoformat() if dd and int(dd) > 0 else None})
    return {
        "meta": {"source": "notifications._unlogged_templates + periods"},
        "today": TODAY.isoformat(),
        "unlogged_ids": unlogged_ids,
        "started_ids": started_ids,
        "due_cases": due_cases,
        "board": build_board(),
    }


def main() -> None:
    if '--check' in sys.argv:
        want = OUT.read_text(encoding='utf-8') if OUT.exists() else ''
        got = json.dumps(build_document(), sort_keys=True, indent=2)
        sys.exit(0 if got + '\n' == want else 1)
    doc = build_document()
    OUT.write_text(json.dumps(doc, sort_keys=True, indent=2) + '\n',
                   encoding='utf-8')
    print("WROTE " + str(OUT.relative_to(ROOT)) + " unlogged=" + str(len(doc["unlogged_ids"])))


if __name__ == "__main__":
    main()
