"""
Regression tests for backup_db (db.py): same-day force backups must capture
later changes, writes must be atomic (no stray .tmp files), and the daily
marker must keep non-forced calls to one backup per day. Before a schema change,
init_db keeps a checked copy (NJO-195).
"""

import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

import db as db_module
from db import (
    init_db, create_user, delete_user_account, backup_db,
    add_expense, username_exists, get_user_by_username,
)
from auth import hash_password

TEST_USERNAME = "backup_test_user"
TEST_EMAIL    = "backup_test@example.com"


@pytest.fixture()
def test_user():
    init_db()
    if username_exists(TEST_USERNAME):
        delete_user_account(get_user_by_username(TEST_USERNAME)["id"])
    uid = create_user(TEST_USERNAME, TEST_EMAIL, hash_password("test1234"),
                      "Backup Tester")
    yield uid
    delete_user_account(uid)


def _count_rows(db_path: str, table: str) -> int:
    con = db_module._raw_connect(db_path)   # backups are encrypted
    try:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        con.close()


def test_force_backup_captures_same_day_changes(test_user):
    first = backup_db(force=True)
    assert first and os.path.exists(first)

    # Non-forced call on the same day is a no-op (daily marker).
    assert backup_db() is None

    # A change made AFTER the morning backup...
    add_expense(test_user, {
        "date": date(2025, 6, 1), "category": "Food & Dining",
        "subcategory": "Groceries", "description": "Second run",
        "amount": 9.99, "currency": "EUR", "amount_eur": 9.99,
        "recurring": False, "notes": "",
    })

    # ...must be captured by a forced backup later the same day.
    second = backup_db(force=True)
    assert second and second != first and os.path.exists(second)
    assert _count_rows(second, "expenses") == _count_rows(first, "expenses") + 1


def test_backup_is_atomic_no_tmp_files(test_user):
    backup_db(force=True)
    leftovers = [f for f in os.listdir(db_module.BACKUP_DIR) if f.endswith(".tmp")]
    assert leftovers == []


def test_backup_prunes_old_files(test_user):
    # Plant a file older than retention; a forced backup should remove it.
    old = os.path.join(db_module.BACKUP_DIR, "expense_tracker_2000-01-01_000000_x.db")
    os.makedirs(db_module.BACKUP_DIR, exist_ok=True)
    with open(old, "wb") as f:
        f.write(b"")
    backup_db(force=True)
    assert not os.path.exists(old)


# ── Before a schema change (NJO-195) ──────────────────────────────────────────
# Each start here is a real process, because init_db migrates only once in a process.

# A file from before the schema number, with a missing column and two budgets that the
# repair of old category names merges into one of 350.
OLD_FILE = """
db.init_db()
uid = db.create_user("old", "old@example.com", "hash", "Old")
with db.get_session() as s:
    for subcategory, amount in (("", 100), ("Groceries", 250)):
        s.add(db.Budget(user_id=uid, year=2026, month=12, category="Food & Dining",
                        subcategory=subcategory, budgeted_eur=amount))
with db.get_engine().begin() as conn:
    conn.exec_driver_sql("ALTER TABLE user_settings DROP COLUMN tax_model")
    conn.exec_driver_sql("PRAGMA user_version = 0")
"""
# A step after the repair of the category names fails.
FAILING_STEP = """
def fail(engine):
    raise RuntimeError("this step fails")
db._enforce_milestone_uniqueness = fail
"""


def _app(folder, code, **env):
    return subprocess.Popen(
        [sys.executable, "-c", "import db\n" + code],
        cwd=Path(__file__).resolve().parents[1], text=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env={**os.environ, "DB_PATH": str(folder / "app.db"),
                                     "BACKUP_DIR": str(folder / "backups"), **env})


def _run(folder, code, **env):
    process = _app(folder, code, **env)
    _out, err = process.communicate(timeout=120)
    return process.returncode, err


def _read(path):
    """The schema number, the budgets and the columns of the settings."""
    con = db_module._raw_connect(str(path))
    try:
        return (con.execute("PRAGMA user_version").fetchone()[0],
                [row[0] for row in con.execute("SELECT budgeted_eur FROM budgets ORDER BY id")],
                {row[1] for row in con.execute("PRAGMA table_info(user_settings)")})
    finally:
        con.close()


def _copies(folder):
    return sorted((folder / "backups").glob(f"before_schema_{db_module.SCHEMA_NUMBER}_*.db"))


def test_a_schema_change_keeps_a_copy_from_before(tmp_path):
    assert _run(tmp_path, OLD_FILE) == (0, "")
    assert not (tmp_path / "backups").exists()  # a new file has nothing to keep

    assert _run(tmp_path, "db.init_db()") == (0, "")

    number, budgets, columns = _read(tmp_path / "app.db")
    assert (number, budgets) == (db_module.SCHEMA_NUMBER, [350])
    assert "tax_model" in columns
    [copy] = _copies(tmp_path)
    number, budgets, columns = _read(copy)
    assert (number, budgets) == (0, [100, 250])
    assert "tax_model" not in columns

    assert _run(tmp_path, "db.init_db()") == (0, "")
    assert _copies(tmp_path) == [copy]


@pytest.mark.parametrize("fault", [
    "open(db.BACKUP_DIR, 'w').close()",  # no folder can be made
    "db.os.replace = lambda *_: 1 / 0",
    # The copy is damaged: its second page holds only zeros.
    """
connect = db._raw_connect
def damage(path=None):
    if path and path.endswith(".tmp") and db.os.path.exists(path):
        with open(path, "r+b") as f:
            f.seek(4096)
            f.write(bytes(4096))
    return connect(path)
db._raw_connect = damage""",
])
def test_without_a_good_copy_nothing_changes(tmp_path, fault):
    assert _run(tmp_path, OLD_FILE) == (0, "")
    before = _read(tmp_path / "app.db")

    code, error = _run(tmp_path, fault + "\ntry:\n    db.init_db()\n"
                       "finally:\n    assert db.LAST_BACKUP_ERROR")

    assert code == 1 and "AssertionError" not in error
    assert _read(tmp_path / "app.db") == before
    if (tmp_path / "backups").is_dir():
        assert list((tmp_path / "backups").iterdir()) == []


def test_a_failed_schema_change_still_gets_the_daily_backup(tmp_path):
    assert _run(tmp_path, OLD_FILE) == (0, "")

    code, error = _run(tmp_path, FAILING_STEP
                       + "from services import daily_jobs\ndaily_jobs.run_due_jobs()")

    assert code == 0 and "this step fails" in error
    assert len(list((tmp_path / "backups").glob("expense_tracker_*.db"))) == 1
    assert _read(_copies(tmp_path)[0])[1] == [100, 250]


def test_the_last_three_copies_stay_and_the_first_one_of_a_failed_change(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "BACKUP_DIR", str(tmp_path))
    init_db()

    def migrate(number, times):
        monkeypatch.setattr(db_module, "SCHEMA_NUMBER", number)
        made = []
        for _ in range(times):
            before = set(os.listdir(tmp_path))
            db_module._backup_before_migration()
            [new] = set(os.listdir(tmp_path)) - before
            made.append(new)
        return made

    [_eight], [nine], [ten], [eleven] = (migrate(number, 1) for number in (8, 9, 10, 11))
    assert set(os.listdir(tmp_path)) == {nine, ten, eleven}
    tries = migrate(12, 5)
    assert set(os.listdir(tmp_path)) == {tries[0], *tries[-3:]}


def test_two_processes_that_start_together_make_one_copy(tmp_path):
    start = ("import time\nfrom pathlib import Path\nPath(f'{db.DB_PATH}.ready{db.os.getpid()}').touch()\n"
             "while not Path(f'{db.DB_PATH}.go').exists():\n    time.sleep(0.001)\ndb.init_db()")
    assert _run(tmp_path, OLD_FILE) == (0, "")
    both = [_app(tmp_path, start) for _ in range(2)]
    deadline = time.monotonic() + 60
    while len(list(tmp_path.glob("app.db.ready*"))) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    (tmp_path / "app.db.go").touch()

    assert [(p.communicate(timeout=120)[1], p.returncode) for p in both] == [("", 0)] * 2
    assert _read(tmp_path / "app.db")[1] == [350]
    [copy] = _copies(tmp_path)
    assert _read(copy)[1] == [100, 250]


@pytest.mark.parametrize("plaintext", [False, True])
def test_a_file_of_a_newer_version_is_not_changed(tmp_path, plaintext):
    newer = OLD_FILE.replace("user_version = 0", f"user_version = {db_module.SCHEMA_NUMBER + 1}")
    # A plaintext file must also not be encrypted.
    made_with = {"EXPENSE_TRACKER_NO_ENCRYPT": "1"} if plaintext else {}
    assert _run(tmp_path, newer + "db.get_engine().dispose()", **made_with) == (0, "")
    before = (tmp_path / "app.db").read_bytes()
    assert before.startswith(b"SQLite format 3") == plaintext

    for code in ("db.init_db()", "db.backup_db(force=True)", "db.get_settings(1)"):
        status, error = _run(tmp_path, code)
        assert status == 1 and "A newer version of Expense Tracker made this database" in error
        assert (tmp_path / "app.db").read_bytes() == before
    assert not (tmp_path / "backups").exists()
