import sys
from pathlib import Path

import app_paths
import launcher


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
