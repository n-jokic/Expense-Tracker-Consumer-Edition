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


def test_release_120_metadata_and_packaged_diagnostics():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    installer = (ROOT / "installer.iss").read_text(encoding="utf-8")
    build = (ROOT / "build_exe.bat").read_text(encoding="utf-8")

    assert readme.startswith("# 💰 Expense Tracker — Consumer Edition (v1.2.0)")
    assert "## What's new in 1.2.0" in readme
    for phrase in (
        "shared visual shell",
        "KPI-first dashboard",
        "main period controls",
        "three validated recipes",
        "local ML readiness",
        "RapidOCR with the small PP-OCRv6 model",
        "the receipt page calls the service-owned RapidOCR",
        "typed local fallback is disclosed in the review UI",
        "images are never uploaded by the receipt flow",
        "OvisOCR2 remains a loopback adapter for internal/benchmark use",
        "is not selectable in the receipt UI",
        "separate cloud OCR opt-in remains explicit in AI",
        "overview-first Travel and Portfolio",
        "Expo/React Native companion",
        "%LOCALAPPDATA%\\ExpenseTracker",
        "offline browser state",
        "complex drag-drop",
        "native-window requirements",
        "Settings → Notifications → AI assistant",
        "plain HTTP",
        "full Python suite passes (1,097 tests)",
        "no known vulnerabilities reported by `pip-audit`",
        "packaged executable passes its app, OCR, Streamlit, and phone-sync API checks",
        "dist\\installer\\ExpenseTracker-Setup.exe",
    ):
        assert phrase in readme

    assert '#define AppVersion "1.2.0"' in installer
    smoke = build.index("ExpenseTracker.exe --smoke")
    ocr_smoke = build.index("ExpenseTracker.exe --ocr-smoke")
    installer_step = build.index("iscc installer.iss")
    assert smoke < installer_step and ocr_smoke < installer_step
