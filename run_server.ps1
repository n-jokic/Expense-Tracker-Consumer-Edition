# ── Expense Tracker — run the server and make it reachable from your phone ──
# Usage:  .\run_server.ps1   (or right-click → "Run with PowerShell")
# Plain HTTP by default (local/LAN use). To enable HTTPS with a self-signed
# certificate instead, set:  $env:EXPENSE_TRACKER_TLS = "1"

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
Write-Host "   The app opens at http://localhost:8501"
Write-Host "   On your phone (same Wi-Fi), scan the QR code in the"
Write-Host "   sidebar or open the Network URL shown when the app starts."
Write-Host "   (Optional) For HTTPS with a self-signed certificate, set"
Write-Host "   EXPENSE_TRACKER_TLS=1 before running this script."
Write-Host ""
Write-Host "   FIRST RUN: if Windows Firewall asks, allow access on"
Write-Host "   Private networks."
Write-Host " ============================================================"
Write-Host ""

# Install dependencies if Streamlit is missing
& $python -c "import streamlit" 2>$null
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

# TLS is OPT-IN: set EXPENSE_TRACKER_TLS=1 to serve HTTPS with a self-signed
# certificate (the sync API below reads the same variable).
$useTls = ($env:EXPENSE_TRACKER_TLS -eq "1")

if ($useTls) {
    # No-op when data\certs\cert.pem and key.pem already exist.
    & $python make_cert.py
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Failed to create the TLS certificate. Install cryptography and retry." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }
}

# Optionally start the phone sync API (port 8502) in a separate window —
# only when nothing is already listening there.
$apiAlreadyUp = Get-NetTCPConnection -LocalPort 8502 -State Listen -ErrorAction SilentlyContinue
if (-not $apiAlreadyUp) {
    Start-Process -FilePath $python -ArgumentList "api.py" -WorkingDirectory $PSScriptRoot -WindowStyle Minimized
} else {
    Write-Host ""
    Write-Host "   Sync API already running on port 8502 - skipping."
}

$streamlitArgs = @(
    "run", "app.py",
    "--server.address", "0.0.0.0",
    "--server.headless", "true"
)
if ($useTls) {
    $streamlitArgs += "--server.sslCertFile", "data\certs\cert.pem"
    $streamlitArgs += "--server.sslKeyFile", "data\certs\key.pem"
}
& $python -m streamlit @streamlitArgs
