@echo off
rem -- Expense Tracker: start the desktop app and its phone sync API --
rem The phone sync API uses HTTPS. Plain HTTP:  set EXPENSE_TRACKER_TLS=0
rem Data folder: "data" next to this file, or EXPENSE_TRACKER_DATA_DIR.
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
echo    The app opens in its own window. Keep this window open.
echo.
echo    FIRST RUN: if Windows Firewall asks, allow access on
echo    Private networks. Your phone needs it to sync.
echo  ============================================================
echo.

rem Install dependencies if one is missing
"%PYTHON%" -c "import streamlit, webview" >nul 2>nul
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

rem Build the pages when they are missing or older than their source files.
"%PYTHON%" tools\build_desktop_ui.py
if errorlevel 1 goto :ui_failed

rem The launcher starts the phone sync API and opens the window. It also makes
rem the TLS certificate once, in the data folder.
"%PYTHON%" launcher.py
if errorlevel 1 (
    pause
    exit /b 1
)
exit /b 0

:ui_failed
echo The desktop pages could not be built. See the message above.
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

