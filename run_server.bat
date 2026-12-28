@echo off
rem ── Expense Tracker — run the server and make it reachable from your phone ──
rem The app uses plain HTTP by default, the phone sync API uses HTTPS.
rem HTTPS for both (self-signed certificate):  set EXPENSE_TRACKER_TLS=1
rem Plain HTTP for both:                       set EXPENSE_TRACKER_TLS=0
cd /d "%~dp0"
setlocal EnableExtensions

rem Always use a validated repo-local interpreter. Do not activate a copied
rem venv whose launcher can point at a deleted absolute Python path.
set "PYTHON="
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys; print(sys.executable)" >nul 2>nul
    if not errorlevel 1 set "PYTHON=%CD%\.venv\Scripts\python.exe"
)
if not defined PYTHON if exist ".venv-managed\Scripts\python.exe" (
    ".venv-managed\Scripts\python.exe" -c "import sys; print(sys.executable)" >nul 2>nul
    if not errorlevel 1 set "PYTHON=%CD%\.venv-managed\Scripts\python.exe"
)
if not defined PYTHON (
    where uv >nul 2>nul
    if errorlevel 1 goto :python_missing
    set "UV_CACHE_DIR=%CD%\.uv-cache-build"
    echo No usable repo-local Python was found. Creating .venv with uv...
    uv venv --clear --python 3.12 ".venv"
    if errorlevel 1 goto :venv_failed
    set "PYTHON=%CD%\.venv\Scripts\python.exe"
)
"%PYTHON%" -c "import sys; print('Using', sys.executable)"
if errorlevel 1 goto :python_missing

echo.
echo  ============================================================
echo    Expense Tracker
echo  ============================================================
echo    The app opens at http://localhost:8501
echo    On your phone (same Wi-Fi), scan the QR code in the
echo    sidebar or open the Network URL shown when the app starts.
echo    (Optional) For HTTPS with a self-signed certificate, set
echo    EXPENSE_TRACKER_TLS=1 before running this script.
echo.
echo    FIRST RUN: if Windows Firewall asks, allow access on
echo    Private networks.
echo  ============================================================
echo.

rem Install dependencies if Streamlit is missing
"%PYTHON%" -c "import streamlit" >nul 2>nul
if errorlevel 1 (
    echo Installing dependencies...
    where uv >nul 2>nul
    if not errorlevel 1 (
        set "UV_CACHE_DIR=%CD%\.uv-cache-build"
        uv pip install --python "%PYTHON%" -r requirements.txt
    ) else (
        "%PYTHON%" -m pip install -r requirements.txt
    )
    if errorlevel 1 goto :deps_failed
)

rem The local-AI runtime (llama-cpp-python) is OPTIONAL — warn, never fail.
"%PYTHON%" -c "import llama_cpp" >nul 2>nul
if errorlevel 1 (
    echo.
    echo    NOTE: the optional local-AI runtime ^(llama-cpp-python^) is not
    echo    installed. The app works without it - the Local AI provider in
    echo    Settings will show a "runtime missing" notice.
    echo    To enable it, run:
    echo      .venv\Scripts\python.exe -m pip install -r requirements-ai.txt
    echo.
)

rem EXPENSE_TRACKER_TLS=1 serves the app over HTTPS too. The sync API below
rem uses HTTPS unless the variable is 0. Both share one certificate.
set USE_TLS=0
if "%EXPENSE_TRACKER_TLS%"=="1" set USE_TLS=1
set "STATE_DIR=%EXPENSE_TRACKER_DATA_DIR%"
if not defined STATE_DIR set "STATE_DIR=%CD%\data"
set "EXPENSE_TRACKER_DATA_DIR=%STATE_DIR%"
if not exist "%STATE_DIR%" mkdir "%STATE_DIR%"
if not "%EXPENSE_TRACKER_TLS%"=="0" (
    rem make_cert.py and Streamlit use the same configured state directory.
    "%PYTHON%" make_cert.py
    if errorlevel 1 (
        echo Failed to create the TLS certificate. Install cryptography and retry.
        pause
        exit /b 1
    )
)

rem Start or validate the phone sync API. API_PORT takes precedence over the
rem legacy SYNC_PORT name. An unknown listener is never silently reused.
set "SYNC_PORT=%EXPENSE_TRACKER_API_PORT%"
if not defined SYNC_PORT set "SYNC_PORT=%EXPENSE_TRACKER_SYNC_PORT%"
if not defined SYNC_PORT set "SYNC_PORT=8502"
set "EXPENSE_TRACKER_API_PORT=%SYNC_PORT%"
set "EXPENSE_TRACKER_SYNC_PORT=%SYNC_PORT%"
set "API_PID="
powershell -NoProfile -Command "$p=[int]('%SYNC_PORT%'); if ($p -lt 1 -or $p -gt 65535) { exit 5 }; $listener=Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -in @('0.0.0.0','127.0.0.1','::','::1') }; if (-not $listener) { exit 2 }"
if errorlevel 5 goto :api_config_failed
if errorlevel 2 (
    for /f "delims=" %%P in ('powershell -NoProfile -Command "$p=Start-Process -FilePath '%PYTHON%' -ArgumentList 'api.py' -WorkingDirectory '%CD%' -WindowStyle Minimized -PassThru; $p.Id"') do set "API_PID=%%P"
) else (
    "%PYTHON%" launcher.py --api-health 3
    if errorlevel 1 goto :api_unknown
    echo.
    echo    Verified Sync API already running on port %SYNC_PORT% - skipping.
)

rem A newly started API must prove it is Sync v4 before Streamlit starts.
"%PYTHON%" launcher.py --api-health 60
if errorlevel 1 goto :api_start_failed

if "%USE_TLS%"=="1" (
    "%PYTHON%" -m streamlit run app.py --server.address 0.0.0.0 --server.sslCertFile "%STATE_DIR%\certs\cert.pem" --server.sslKeyFile "%STATE_DIR%\certs\key.pem" --server.headless true
) else (
    "%PYTHON%" -m streamlit run app.py --server.address 0.0.0.0 --server.headless true
)

if defined API_PID powershell -NoProfile -Command "$p=Get-Process -Id %API_PID% -ErrorAction SilentlyContinue; if ($p -and $p.Path -eq '%PYTHON%') { Stop-Process -Id %API_PID% -Force }"

pause
exit /b %errorlevel%

:api_config_failed
echo EXPENSE_TRACKER_API_PORT or EXPENSE_TRACKER_SYNC_PORT must be between 1 and 65535.
pause
exit /b 1

:api_unknown
echo A listener exists on port %SYNC_PORT%, but it is not a healthy Sync API v4 service.
echo Close the conflicting service and retry.
pause
exit /b 1

:api_start_failed
if defined API_PID powershell -NoProfile -Command "$p=Get-Process -Id %API_PID% -ErrorAction SilentlyContinue; if ($p -and $p.Path -eq '%PYTHON%') { Stop-Process -Id %API_PID% -Force }"
echo Sync API v4 did not become healthy on port %SYNC_PORT%.
pause
exit /b 1

:python_missing
echo No usable repo-local Python was found. Install uv or Python 3.12, then retry.
echo The server will not use an unrelated global interpreter.
pause
exit /b 1

:venv_failed
echo uv could not create .venv. Check uv installation, Python 3.12 availability, and network access.
pause
exit /b 1

:deps_failed
echo Failed to install dependencies. Install uv or pip for the selected local Python, then retry.
pause
exit /b 1

