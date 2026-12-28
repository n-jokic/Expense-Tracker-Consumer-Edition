# -- Expense Tracker: start the desktop app and its phone sync API --
# Usage:  .\run_server.ps1   (or right-click, "Run with PowerShell")
# The phone sync API uses HTTPS. Plain HTTP:  $env:EXPENSE_TRACKER_TLS = "0"
# Data folder: "data" next to this file, or $env:EXPENSE_TRACKER_DATA_DIR.

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Test-LocalPython([string] $candidate) {
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $false }
    & $candidate -c "import sys; print(sys.executable)" *> $null
    return $LASTEXITCODE -eq 0
}

# Do not activate a copied venv: its launcher can still point at a deleted
# absolute interpreter. Invoke the validated executable directly instead.
$python = $null
foreach ($candidate in @(
    (Join-Path $PSScriptRoot ".venv\Scripts\python.exe"),
    (Join-Path $PSScriptRoot ".venv-managed\Scripts\python.exe")
)) {
    if (Test-LocalPython $candidate) { $python = $candidate; break }
}

if (-not $python) {
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uv) {
        Write-Host "No usable repo-local Python was found. Install uv or Python 3.12, then retry." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }
    $env:UV_CACHE_DIR = Join-Path $PSScriptRoot ".uv-cache-build"
    Write-Host "No usable repo-local Python was found. Creating .venv with uv..."
    & $uv.Source venv --clear --python 3.12 (Join-Path $PSScriptRoot ".venv")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "uv could not create .venv. Check uv installation, Python 3.12 availability, and network access." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }
    $python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
}

if (-not (Test-LocalPython $python)) {
    Write-Host "The selected repo-local Python could not be started: $python" -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

Write-Host "Using Python: $python"
$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv) { $env:UV_CACHE_DIR = Join-Path $PSScriptRoot ".uv-cache-build" }

Write-Host ""
Write-Host " ============================================================"
Write-Host "   Expense Tracker"
Write-Host " ============================================================"
Write-Host "   The app opens in its own window. Keep this window open."
Write-Host ""
Write-Host "   FIRST RUN: if Windows Firewall asks, allow access on"
Write-Host "   Private networks. Your phone needs it to sync."
Write-Host " ============================================================"
Write-Host ""

# Install dependencies if one is missing
& $python -c "import streamlit, webview" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing dependencies..."
    if ($uv) {
        & $uv.Source pip install --python $python -r (Join-Path $PSScriptRoot "requirements.txt")
    } else {
        & $python -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Failed to install dependencies. Install uv or pip for the selected local Python, then retry." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }
}

# The local-AI runtime (llama-cpp-python) is OPTIONAL — warn, never fail.
& $python -c "import llama_cpp" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "   NOTE: the optional local-AI runtime (llama-cpp-python) is not" -ForegroundColor Yellow
    Write-Host "   installed. The app works without it - the Local AI provider in" -ForegroundColor Yellow
    Write-Host "   Settings will show a 'runtime missing' notice." -ForegroundColor Yellow
    Write-Host "   To enable it, run:" -ForegroundColor Yellow
    Write-Host "     .venv\Scripts\python.exe -m pip install -r requirements-ai.txt" -ForegroundColor Yellow
    Write-Host ""
}

# Build the pages when they are missing or older than their source files.
& $python tools\build_desktop_ui.py
if ($LASTEXITCODE -ne 0) {
    Write-Host "The desktop pages could not be built. See the message above." -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

# The launcher starts the phone sync API and opens the window. It also makes
# the TLS certificate once, in the data folder.
& $python launcher.py
exit $LASTEXITCODE
