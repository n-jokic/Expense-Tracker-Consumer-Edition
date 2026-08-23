@echo off
rem ── Expense Tracker — run the server and make it reachable from your phone ──
rem Plain HTTP by default (local/LAN use). To enable HTTPS with a self-signed
rem certificate instead, set:  set EXPENSE_TRACKER_TLS=1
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

rem TLS is OPT-IN: set EXPENSE_TRACKER_TLS=1 to serve HTTPS with a self-signed
rem certificate (the sync API below reads the same variable).
set USE_TLS=0
if "%EXPENSE_TRACKER_TLS%"=="1" set USE_TLS=1
if "%USE_TLS%"=="1" (
    rem No-op when data\certs\cert.pem and key.pem already exist.
    "%PYTHON%" make_cert.py
    if errorlevel 1 (
        echo Failed to create the TLS certificate. Install cryptography and retry.
        pause
        exit /b 1
    )
)

rem Optionally start the phone sync API (port 8502) — only when nothing is
rem already listening there (a second instance would die on the taken port).
netstat -ano | findstr ":8502" >nul 2>nul
if errorlevel 1 (
    start "ExpenseTracker Sync API" /min /d "%CD%" "%PYTHON%" api.py
) else (
    echo.
    echo    Sync API already running on port 8502 - skipping.
)

if "%USE_TLS%"=="1" (
    "%PYTHON%" -m streamlit run app.py --server.address 0.0.0.0 --server.sslCertFile data\certs\cert.pem --server.sslKeyFile data\certs\key.pem --server.headless true
) else (
    "%PYTHON%" -m streamlit run app.py --server.address 0.0.0.0 --server.headless true
)

pause
exit /b %errorlevel%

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
