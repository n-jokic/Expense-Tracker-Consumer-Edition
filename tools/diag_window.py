"""Temporary (NJO-106): why does the window of the packaged program open no debugging port?"""
import ctypes, os, subprocess, tempfile, time, urllib.request, winreg
from ctypes import wintypes
from pathlib import Path

EXE = str(Path("dist/ExpenseTracker/ExpenseTracker.exe").resolve())
user32 = ctypes.windll.user32

def ps(text):
    out = subprocess.run(["powershell", "-NoProfile", "-Command", text], capture_output=True, text=True, errors="replace")
    print(out.stdout.strip()[:6000], out.stderr.strip()[:800], flush=True)

def windows():
    def text(handle):
        buffer = ctypes.create_unicode_buffer(600)
        user32.SendMessageTimeoutW(handle, 0x000D, 600, buffer, 2, 500, None)
        return buffer.value
    kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def one(handle, _):
        if user32.IsWindowVisible(handle):
            inner = []
            user32.EnumChildWindows(handle, kind(lambda child, _: inner.append(text(child)) or True), 0)
            print("  window:", repr(text(handle)), [value for value in inner if value][:8], flush=True)
        return True
    user32.EnumWindows(kind(one), 0)

def attempt(name, port, env, registry=False):
    print(f"===== {name}", flush=True)
    key = r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
    if registry:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
            winreg.SetValueEx(handle, "ExpenseTracker.exe", 0, winreg.REG_SZ, f"--remote-debugging-port={port}")
    data = tempfile.mkdtemp()
    program = subprocess.Popen([EXE], env={**os.environ, "EXPENSE_TRACKER_DATA_DIR": data, **env})
    opened = None
    for second in range(75):
        time.sleep(1)
        try:
            opened = urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2).read().decode()[:700]
            print("OPEN after", second, "s", opened, flush=True)
            break
        except Exception as error:
            last = error
    if opened is None:
        print("NOT OPEN:", last, "exit code:", program.poll())
    windows()
    ps("Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'webview|ExpenseTracker' } | ForEach-Object { $_.Name + ' :: ' + $_.CommandLine.Substring(0, [Math]::Min(900, $_.CommandLine.Length)) }")
    print("data:", sorted(str(p.relative_to(data)) for p in Path(data).rglob("*") if p.is_file())[:25], flush=True)
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(program.pid)], capture_output=True)
    time.sleep(3)

ps("Get-ItemProperty 'HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}' | Select-Object name, pv | Format-List; [Environment]::UserInteractive; whoami")
attempt("environment", 9331, {"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "--remote-debugging-port=9331"})
attempt("registry", 9332, {}, registry=True)
