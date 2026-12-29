"""Logic-level checks on installer.iss (slice D / backlog #4).

Inno Setup is not installed on every dev machine (build_exe.bat skips iscc with
a warning), so these tests pin the installer contract at the text level:
user-data preservation on uninstall, single-instance / clean-upgrade guards,
WebView2 Evergreen detection plus bootstrapper fallback, and a stable upgrade
identity. Physical clean-install/upgrade/uninstall runs remain a separate gate.
"""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

APP_ID_LINE = "AppId={{E0A6F4D9-1A79-47AF-9D2F-CFAAF5155663}"
WEBVIEW2_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/?linkid=2099617"


def _installer_source():
    return (ROOT / "installer.iss").read_text(encoding="utf-8")


def _sections(text):
    """Map Inno section name -> list of non-comment lines."""
    sections = {}
    current = None
    for line in text.splitlines():
        stripped = line.strip()
        header = re.match(r"^\[([A-Za-z]+)\]$", stripped)
        if header:
            current = header.group(1)
            sections.setdefault(current, [])
        elif current is not None and not stripped.startswith(";"):
            sections[current].append(stripped)
    return sections


def _delete_directives(text):
    return [
        stripped
        for entries in _sections(text).values()
        for stripped in entries
        if stripped.lower().startswith("type:")
    ]


def test_uninstall_and_install_delete_never_touch_user_data_dirs():
    text = _installer_source()
    directives = _delete_directives(text)
    assert directives, "expected explicit delete directives ([UninstallDelete])"
    for directive in directives:
        lowered = directive.lower()
        assert "{app}" in lowered
        assert "{localappdata}" not in lowered
        assert "{userappdata}" not in lowered
    assert "; User data lives in %LOCALAPPDATA%\\ExpenseTracker and is intentionally retained." in text
    assert 'Name: "{userappdata}\\ExpenseTracker"' not in text


def test_single_instance_and_clean_upgrade_guards_stay_declared():
    text = _installer_source()
    assert "AppMutex=Local\\ExpenseTrackerLauncher" in text
    assert "CloseApplications=force" in text
    assert "CloseApplicationsFilter=ExpenseTracker.exe" in text


def test_webview2_detection_targets_official_evergreen_registry_keys():
    text = _installer_source()
    code = text.split("[Code]", 1)[1]
    assert WEBVIEW2_GUID in code
    assert "Microsoft\\EdgeUpdate\\Clients" in code
    # All registry views: machine-wide 64/32-bit (HKLM32 resolves to the
    # documented WOW6432Node key) and per-user 64/32-bit.
    for root in ("HKLM64", "HKLM32", "HKCU64", "HKCU32"):
        assert "RegQueryStringValue(" + root + ", WebView2Key, 'pv', Pv)" in code
    assert "CompareStr(Pv, '0.0.0.0') <> 0" in code
    assert "if WebView2RuntimeInstalled() then" in code


def test_missing_webview2_runtime_triggers_evergreen_bootstrapper():
    text = _installer_source()
    assert '#define WebView2BootstrapperUrl "' + WEBVIEW2_BOOTSTRAPPER_URL + '"' in text
    assert "'/silent /install'" in text
    assert "DownloadTemporaryFile(" in text
    # Offline failure is explicit, and bundling the bootstrapper stays possible.
    assert "downloading it failed" in text
    assert "Connect to the internet and rerun setup" in text
    assert "#ifdef WebView2BootstrapperFile" in text
    assert 'Source: "{#WebView2BootstrapperFile}"; DestDir: "{tmp}"; Flags: deleteafterinstall' in text


def test_bootstrapper_runs_only_after_detection_fails_and_is_rechecked():
    text = _installer_source()
    code = text.split("[Code]", 1)[1]
    detect_fn = code.index("function WebView2RuntimeInstalled")
    flow_fn = code.index("function PrepareToInstall")
    early_detect = code.index("if WebView2RuntimeInstalled() then")
    download = code.index("DownloadTemporaryFile(")
    exec_index = code.index("Exec(ExpandConstant")
    silent = code.index("'/silent /install'")
    recheck = code.index("if not WebView2RuntimeInstalled() then", exec_index)
    assert detect_fn < flow_fn
    assert flow_fn < early_detect < download
    assert exec_index < silent < recheck


def test_upgrade_path_reuses_app_identity_and_install_dir():
    text = _installer_source()
    assert APP_ID_LINE in text
    assert "DefaultDirName={autopf}\\ExpenseTracker" in text
    assert "UsePreviousAppId=no" not in text
    assert "UsePreviousDir=no" not in text
    assert "AppVersion={#AppVersion}" in text
    assert '#define AppVersion "1.2.1"' in text
