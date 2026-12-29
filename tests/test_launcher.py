import sys
from pathlib import Path

import app_paths
import launcher


def test_first_launch_migrates_legacy_state_once(tmp_path, monkeypatch):
    project = tmp_path / "bundle"
    legacy = project / "data"
    (legacy / "backups").mkdir(parents=True)
    (legacy / "certs").mkdir()
    for relative, content in (("expense_tracker.db", b"encrypted-db"),
                              (".secret_key", b"key"),
                              ("backups/old.db", b"backup"),
                              ("certs/cert.pem", b"cert")):
        (legacy / relative).write_bytes(content)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    state = Path(launcher._prepare_state(str(project)))
    assert (state / "expense_tracker.db").read_bytes() == b"encrypted-db"
    assert (state / ".secret_key").read_bytes() == b"key"
    assert (state / "backups/old.db").exists()
    assert (state / "certs/cert.pem").exists()

    (state / ".secret_key").write_bytes(b"new-key")
    launcher._prepare_state(str(project))
    assert (state / ".secret_key").read_bytes() == b"new-key"


def test_source_start_uses_the_data_folder_of_run_server(tmp_path, monkeypatch):
    """The desktop app from source must open the entries, key, certificate and
    paired phones that run_server.bat keeps in `data`, whatever is in the user
    folder of an installed copy."""
    installed = tmp_path / "local" / "ExpenseTracker"
    installed.mkdir(parents=True)
    (installed / "api.log").write_text("old log")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.delenv("EXPENSE_TRACKER_DATA_DIR", raising=False)
    source_data = Path(launcher.__file__).resolve().parent / "data"
    assert Path(launcher._state_dir()) == app_paths.state_dir() == source_data

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert Path(launcher._state_dir()) == app_paths.state_dir() == installed
