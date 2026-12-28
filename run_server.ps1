# ── Expense Tracker — run the server and make it reachable from your phone ──
# Usage:  .\run_server.ps1   (or right-click → "Run with PowerShell")
# The app uses plain HTTP by default, the phone sync API uses HTTPS.
# HTTPS for both (self-signed certificate):  $env:EXPENSE_TRACKER_TLS = "1"
# Plain HTTP for both:                       $env:EXPENSE_TRACKER_TLS = "0"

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

# EXPENSE_TRACKER_TLS=1 serves the app over HTTPS too. The sync API below uses
# HTTPS unless the variable is 0. Both share one certificate.
$useTls = ($env:EXPENSE_TRACKER_TLS -eq "1")
$stateDir = if ([string]::IsNullOrWhiteSpace($env:EXPENSE_TRACKER_DATA_DIR)) {
    Join-Path $PSScriptRoot "data"
} else { $env:EXPENSE_TRACKER_DATA_DIR }
$env:EXPENSE_TRACKER_DATA_DIR = $stateDir
New-Item -ItemType Directory -Force -Path $stateDir | Out-Null

if ($env:EXPENSE_TRACKER_TLS -ne "0") {
    # make_cert.py and Streamlit use the same configured state directory.
    & $python make_cert.py
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Failed to create the TLS certificate. Install cryptography and retry." -ForegroundColor Red
        Read-Host "Press Enter to exit"
        exit 1
    }
}

# Start or validate the phone sync API. API_PORT takes precedence over the
# legacy SYNC_PORT name. An unknown listener is never silently reused.
$syncPortText = if (-not [string]::IsNullOrWhiteSpace($env:EXPENSE_TRACKER_API_PORT)) { $env:EXPENSE_TRACKER_API_PORT } elseif (-not [string]::IsNullOrWhiteSpace($env:EXPENSE_TRACKER_SYNC_PORT)) { $env:EXPENSE_TRACKER_SYNC_PORT } else { "8502" }
$syncPort = 0
if (-not [int]::TryParse($syncPortText, [ref]$syncPort) -or $syncPort -lt 1 -or $syncPort -gt 65535) {
    Write-Host "EXPENSE_TRACKER_API_PORT or EXPENSE_TRACKER_SYNC_PORT must be between 1 and 65535." -ForegroundColor Red
    exit 1
}
$env:EXPENSE_TRACKER_API_PORT = "$syncPort"
$env:EXPENSE_TRACKER_SYNC_PORT = "$syncPort"
$apiProcess = $null
$apiAlreadyUp = Get-NetTCPConnection -LocalPort $syncPort -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -in @("0.0.0.0", "127.0.0.1", "::", "::1") }
if (-not $apiAlreadyUp) {
    $apiProcess = Start-Process -FilePath $python -ArgumentList "api.py" -WorkingDirectory $PSScriptRoot -WindowStyle Minimized -PassThru
} else {
    & $python launcher.py --api-health 3
    if ($LASTEXITCODE -ne 0) {
        Write-Host "A listener exists on port $syncPort, but it is not a healthy Sync API v4 service. Close the conflicting service and retry." -ForegroundColor Red
        exit 1
    }
    Write-Host ""
    Write-Host "   Verified Sync API already running on port $syncPort - skipping."
}

& $python launcher.py --api-health 60
if ($LASTEXITCODE -ne 0) {
    if ($apiProcess -and -not $apiProcess.HasExited) {
        Stop-Process -Id $apiProcess.Id -Force -ErrorAction SilentlyContinue
    }
    Write-Host "Sync API v4 did not become healthy on port $syncPort." -ForegroundColor Red
    exit 1
}

$streamlitArgs = @(
    "run", "app.py",
    "--server.address", "0.0.0.0",
    "--server.headless", "true"
)
if ($useTls) {
    $streamlitArgs += "--server.sslCertFile", (Join-Path $stateDir "certs\cert.pem")
    $streamlitArgs += "--server.sslKeyFile", (Join-Path $stateDir "certs\key.pem")
}
try {
    & $python -m streamlit @streamlitArgs
} finally {
    if ($apiProcess -and -not $apiProcess.HasExited) {
        Stop-Process -Id $apiProcess.Id -Force -ErrorAction SilentlyContinue
    }
}

