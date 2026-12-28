"""
Shared test configuration.

Isolates the SQLite database: pytest imports this module before any test
module, so setting DB_PATH/BACKUP_DIR here guarantees the whole suite runs
against a throwaway database instead of data/expense_tracker.db.

The assignment is FORCED (not setdefault): an ambient DB_PATH in the shell
would otherwise point the suite — including tests that DROP and recreate
tables — at the live database.
"""

import datetime
import os
import pathlib
import tempfile
import uuid

import pytest
import time_machine

# The run starts after noon of the current day, and the clock then ticks on.
# Otherwise a run that crosses midnight mixes two dates, because many test
# files set TODAY once at import (NJO-27).
time_machine.travel(datetime.datetime.now().astimezone().replace(hour=12)).start()

# DSH harness runs with workspace-write sandbox: writes are only allowed
# under the session workspace. System temp (via tempfile.mkdtemp default)
# is blocked for SQLite opens (Permission denied). Use a workspace-backed
# temp dir so DB files are writable under the sandbox (T2-001 mirror).
_WS = pathlib.Path(__file__).resolve().parent.parent
_TMP_BASE = _WS / "data" / "_pytest_tmp"
_TMP_BASE.mkdir(parents=True, exist_ok=True)
_TMP = str(_TMP_BASE / f"expense_tracker_tests_{uuid.uuid4().hex[:8]}")
os.makedirs(_TMP, exist_ok=True)
_PYTEST_TMP = os.path.join(_TMP, "pytest_runtime")
os.makedirs(_PYTEST_TMP, exist_ok=True)
for _temp_var in ("TEMP", "TMP", "TMPDIR"):
    os.environ[_temp_var] = _PYTEST_TMP
tempfile.tempdir = _PYTEST_TMP
os.environ["DB_PATH"] = os.path.join(_TMP, "test_expense_tracker.db")
os.environ["BACKUP_DIR"] = os.path.join(_TMP, "backups")
# The suite exercises the real encryption path (SQLCipher). A fixed key keeps
# tests hermetic: they never read or generate the live data/.secret_key, and
# the test DB can always be opened by the same key.
os.environ["EXPENSE_TRACKER_DB_KEY"] = "9f2c8e6a1b4d7f3e5c8a2b6d4f1e7c3a5b8d2f6e1a4c7b3d5f8e2a6c1b4d7f3"


# The name that TestClient sends as Host.
from server.desktop.sessions import ALLOWED_HOSTS  # noqa: E402
ALLOWED_HOSTS.add("testserver")


@pytest.fixture()
def desktop():
    """A signed-in desktop client. Imported here because db reads the
    environment above when it is imported."""
    from desktop_client import signed_in
    with signed_in() as client:
        yield client
