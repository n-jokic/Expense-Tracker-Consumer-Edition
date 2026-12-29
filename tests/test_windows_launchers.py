import os
import subprocess
import time
from pathlib import Path

from tools import build_desktop_ui


ROOT = Path(__file__).resolve().parents[1]


def test_windows_launchers_use_validated_repo_python():
    """Keep the launchers from regressing to a broken/global interpreter."""
    for name in ("build_exe.bat", "run_server.bat", "run_server.ps1"):
        source = (ROOT / name).read_text(encoding="utf-8")
        assert ".venv\\Scripts\\python.exe" in source
        assert ".venv-managed\\Scripts\\python.exe" in source
        assert "venv --clear --python 3.12" in source
        assert "activate.bat" not in source.lower()
        assert "activate.ps1" not in source.lower()
        assert ".venv-clean" not in source

    build = (ROOT / "build_exe.bat").read_text(encoding="utf-8")
    server_bat = (ROOT / "run_server.bat").read_text(encoding="utf-8")
    server_ps1 = (ROOT / "run_server.ps1").read_text(encoding="utf-8")
    assert "uv pip install --python" in build
    assert "uv pip install --python" in server_bat
    assert "pip install --python" in server_ps1
    # Both build the pages first, then start the desktop app (the default).
    for source, command in ((server_bat, '"%PYTHON%" '), (server_ps1, "& $python ")):
        start = source.index(command + "launcher.py\n")
        assert source.index("import webview") < start
        assert source.index(command + "tools\\build_desktop_ui.py\n") < start


def test_pytest_runner_resolves_python_and_anchors_repo_root():
    runner = (ROOT / "tools" / "run_pytest.ps1").read_text(encoding="utf-8")
    assert "$repoRoot = Split-Path -Parent $PSScriptRoot" in runner
    assert "Set-Location -LiteralPath $repoRoot" in runner
    assert "resolve_python.ps1" in runner
    assert "& $python -m pytest -p no:cacheprovider @PytestArgs" in runner


def test_release_121_installer_contract_and_packaged_diagnostics():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    installer = (ROOT / "installer.iss").read_text(encoding="utf-8")
    build = (ROOT / "build_exe.bat").read_text(encoding="utf-8")

    assert readme.startswith("# 💰 Expense Tracker — Consumer Edition (v1.2.1)")
    for phrase in (
        "## What's new in 1.2.1",
        "Reliable packaged startup",
        "Explicit receipt OCR policy",
        "Safer upgrades",
        "Sync v4 groundwork",
        "The application remains Streamlit-based in 1.2.1",
        "%LOCALAPPDATA%\\ExpenseTracker",
    ):
        assert phrase in readme
    assert "The Sync v4 protocol is security-hardened" in readme
    assert "The Sync v3 protocol is security-hardened" not in readme
    assert "desktop launcher always serves **plain HTTP**" not in readme
    assert '#define AppVersion "1.2.1"' in installer
    assert "AppVersion={#AppVersion}" in installer
    assert "AppMutex=Local\\ExpenseTrackerLauncher" in installer
    assert "CloseApplications=force" in installer
    assert "CloseApplicationsFilter=ExpenseTracker.exe" in installer
    assert "%LOCALAPPDATA%\\ExpenseTracker" in installer
    assert "Name: \"{userappdata}\\ExpenseTracker\"" not in installer
    smoke = build.index("ExpenseTracker.exe --smoke")
    ocr_smoke = build.index("ExpenseTracker.exe --ocr-smoke")
    installer_step = build.index("iscc installer.iss")
    assert smoke < installer_step and ocr_smoke < installer_step
    # Inno Setup does not add itself to PATH, so the build adds its default folder.
    assert build.index("%ProgramFiles(x86)%\\Inno Setup 6") < installer_step


def _desktop_ui_tree(tmp_path, monkeypatch):
    ui = tmp_path / "desktop_ui"
    for relative, age in (("src/App.tsx", 300), ("index.html", 300), ("package-lock.json", 300),
                          ("node_modules/.package-lock.json", 200), ("dist/index.html", 100)):
        path = ui / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        os.utime(path, (time.time() - age,) * 2)
    monkeypatch.setattr(build_desktop_ui, "UI", ui)
    monkeypatch.setattr(build_desktop_ui.shutil, "which", lambda name: name)
    commands = []
    monkeypatch.setattr(build_desktop_ui.subprocess, "run", lambda command, **kwargs: (
        commands.append(command[1]), subprocess.CompletedProcess(command, 0))[1])
    return ui, commands


def test_current_pages_are_not_built_again(tmp_path, monkeypatch):
    _ui, commands = _desktop_ui_tree(tmp_path, monkeypatch)
    assert build_desktop_ui.main() == 0
    assert commands == []


def test_pages_older_than_their_source_are_built(tmp_path, monkeypatch):
    ui, commands = _desktop_ui_tree(tmp_path, monkeypatch)
    os.utime(ui / "src" / "App.tsx", (time.time(),) * 2)  # the clock of conftest.py
    assert build_desktop_ui.main() == 0
    assert commands == ["run"]
    os.utime(ui / "package-lock.json", (time.time(),) * 2)
    assert build_desktop_ui.main() == 0
    assert commands == ["run", "ci", "run"]


def test_missing_pages_without_npm_stop_the_start(tmp_path, monkeypatch, capsys):
    ui, commands = _desktop_ui_tree(tmp_path, monkeypatch)
    (ui / "dist" / "index.html").unlink()
    monkeypatch.setattr(build_desktop_ui.shutil, "which", lambda name: None)
    assert build_desktop_ui.main() == 1
    assert commands == []
    assert "Node.js" in capsys.readouterr().out
