from pathlib import Path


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
    assert '"%PYTHON%" -m streamlit run app.py' in server_bat
    assert "& $python -m streamlit @streamlitArgs" in server_ps1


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
    assert "CloseApplications=yes" in installer
    assert "CloseApplicationsFilter=ExpenseTracker.exe" in installer
    assert "%LOCALAPPDATA%\\ExpenseTracker" in installer
    assert "Name: \"{userappdata}\\ExpenseTracker\"" not in installer
    smoke = build.index("ExpenseTracker.exe --smoke")
    ocr_smoke = build.index("ExpenseTracker.exe --ocr-smoke")
    installer_step = build.index("iscc installer.iss")
    assert smoke < installer_step and ocr_smoke < installer_step


def test_source_server_scripts_honor_api_port_override():
    batch = (ROOT / "run_server.bat").read_text(encoding="utf-8")
    powershell = (ROOT / "run_server.ps1").read_text(encoding="utf-8")
    assert 'set "SYNC_PORT=%EXPENSE_TRACKER_API_PORT%"' in batch
    assert 'Get-NetTCPConnection -LocalPort $p -State Listen' in batch
    assert "LocalAddress -in @('0.0.0.0','127.0.0.1','::','::1')" in batch
    assert 'Verified Sync API already running on port %SYNC_PORT% - skipping.' in batch
    assert 'not a healthy Sync API v4 service' in batch
    assert "$syncPortText = if" in powershell
    assert "-LocalPort $syncPort -State Listen" in powershell
    assert 'LocalAddress -in @("0.0.0.0", "127.0.0.1", "::", "::1")' in powershell
    assert "Verified Sync API already running on port $syncPort - skipping." in powershell
    assert "not a healthy Sync API v4 service" in powershell
    assert "EXPENSE_TRACKER_SYNC_PORT" in batch
    assert "EXPENSE_TRACKER_SYNC_PORT" in powershell
    assert "%EXPENSE_TRACKER_DATA_DIR%" in batch
    assert 'set "EXPENSE_TRACKER_DATA_DIR=%STATE_DIR%"' in batch
    assert 'set "STATE_DIR=%CD%\\data"' in batch
    assert "$env:EXPENSE_TRACKER_DATA_DIR" in powershell
    assert "$env:EXPENSE_TRACKER_DATA_DIR = $stateDir" in powershell
    assert 'Join-Path $PSScriptRoot "data"' in powershell
    assert '"%STATE_DIR%\\certs\\cert.pem"' in batch
    assert 'Join-Path $stateDir "certs\\cert.pem"' in powershell
    assert "did not become healthy" in batch
    assert "did not become healthy" in powershell
    assert 'set "API_PID="' in batch
    assert "if defined API_PID" in batch
    assert "Stop-Process -Id %API_PID%" in batch
    assert "$apiProcess = Start-Process" in powershell
    assert "Stop-Process -Id $apiProcess.Id" in powershell
