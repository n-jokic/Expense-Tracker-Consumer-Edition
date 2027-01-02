"""The repair of old category names runs once for each database file (NJO-193).

PRAGMA user_version holds the schema number. Each start here is a real process,
because init_db migrates only once in a process.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import db

ROOT = Path(__file__).resolve().parents[1]

# The names that the user chose: "Personal" is an own category.
USER_DATA = """
uid = db.create_user("number", "number@example.com", "hash", "Number")
db.save_settings(uid, {"fun_categories": ["Groceries", "Dining Out"],
                       "travel_categories": ["Entertainment"]})
with db.get_session() as s:
    s.add(db.UserTaxonomy(user_id=uid, category="Personal"))
    s.add(db.Expense(id="own", user_id=uid, date=date(2026, 12, 1), category="Personal",
                     subcategory="", amount=5, amount_eur=5))
    s.add(db.Recurring(id="bill", user_id=uid, category="Personal", subcategory="",
                       amount=5, amount_eur=5))
    s.add(db.BigPurchase(id="sofa", user_id=uid, name="Sofa", category="Personal"))
    s.add(db.Budget(user_id=uid, year=2026, month=12, category="Personal",
                    subcategory="", budgeted_eur=50))
"""

# The same rows in a file from before the number, and a phone that synced since.
OLD_FILE = USER_DATA + """
with db.get_session() as s:
    day = datetime(2026, 12, 1)
    s.add(db.Expense(id="new-name", user_id=uid, date=date(2026, 12, 1), category="Transport",
                     subcategory="Fuel", amount=5, amount_eur=5, updated_at=day))
    s.get(db.Expense, "own").updated_at = day
with db.get_engine().begin() as conn:
    conn.exec_driver_sql("PRAGMA user_version = 0")
"""


def _start(path, code=""):
    """Start the app on this file, run the code, and return all rows and the number."""
    script = f"""
import json
from datetime import date, datetime
import db, sync_core
db.init_db()
{code}
with db.get_engine().connect() as conn:
    rows = {{t.name: [list(r) for r in conn.exec_driver_sql(f'SELECT * FROM "{{t.name}}"')]
            for t in db.Base.metadata.sorted_tables}}
    number = conn.exec_driver_sql("PRAGMA user_version").scalar()
page, _, _ = sync_core.snapshot_page(1, since="2026-12-15T00:00:00")
print(json.dumps([number, rows, [r["id"] for r in page["expenses"]],
                  db.get_settings(1)], default=str))
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, text=True,
                          capture_output=True, env={**os.environ, "DB_PATH": str(path)})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


def _categories(rows, table):
    position = list(db.Base.metadata.tables[table].c.keys()).index("category")
    return [row[position] for row in rows[table]]


def test_a_restart_keeps_the_names_that_the_user_chose(tmp_path):
    first = _start(tmp_path / "new.db", USER_DATA)
    assert first[0] == db.SCHEMA_NUMBER  # directly after the first start

    second = _start(tmp_path / "new.db")

    assert second[:2] == first[:2]
    assert second[3]["fun_categories"] == ["Groceries", "Dining Out"]
    assert second[3]["travel_categories"] == ["Entertainment"]
    for table in ("expenses", "recurring", "big_purchases", "budgets"):
        assert _categories(second[1], table) == ["Personal"], table


def test_an_old_file_is_repaired_at_the_first_start_only(tmp_path):
    assert _start(tmp_path / "old.db", OLD_FILE)[0] == 0

    number, rows, synced, settings = repaired = _start(tmp_path / "old.db")

    assert number == db.SCHEMA_NUMBER
    assert sorted(_categories(rows, "expenses")) == ["Shopping", "Transport"]
    for table in ("recurring", "big_purchases", "budgets"):
        assert _categories(rows, table) == ["Shopping"], table
    assert settings["fun_categories"] == ["Dining Out"]
    assert settings["travel_categories"] == ["Travel"]
    # A phone that synced before gets the repaired expense, and only that one.
    assert synced == ["own"]

    assert _start(tmp_path / "old.db") == repaired
