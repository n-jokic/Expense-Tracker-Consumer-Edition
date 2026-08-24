@echo off
rem ── Build the self-contained Windows x64 installer ──
cd /d "%~dp0"
setlocal EnableExtensions

rem Always use a validated repo-local interpreter. A copied venv can retain
rem an absolute interpreter path that no longer exists on this machine.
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
echo    Expense Tracker - build desktop launcher
echo  ============================================================
echo.

where uv >nul 2>nul
if not errorlevel 1 (
    set "UV_CACHE_DIR=%CD%\.uv-cache-build"
    uv pip install --python "%PYTHON%" pyinstaller==6.16.0
    if errorlevel 1 goto :fail
    uv pip install --python "%PYTHON%" -r requirements.txt
    if errorlevel 1 goto :fail
) else (
    "%PYTHON%" -m pip install --upgrade pip pyinstaller==6.16.0
    if errorlevel 1 goto :pip_missing
    "%PYTHON%" -m pip install -r requirements.txt
    if errorlevel 1 goto :fail
)
"%PYTHON%" -m PyInstaller --noconfirm --clean ExpenseTracker.spec
if errorlevel 1 (
    echo Build failed - see the output above.
    goto :fail
)
dist\ExpenseTracker\ExpenseTracker.exe --smoke
if errorlevel 1 goto :fail
dist\ExpenseTracker\ExpenseTracker.exe --ocr-smoke
if errorlevel 1 goto :fail
where iscc >nul 2>nul
if errorlevel 1 goto :inno_missing
iscc installer.iss
if errorlevel 1 goto :inno_failed
echo.
echo Done! dist\installer\ExpenseTracker-Setup.exe is ready.
if /i not "%CI%"=="1" pause
exit /b 0

:python_missing
echo No usable repo-local Python was found. Install uv or Python 3.12, then retry.
echo The build will not use an unrelated global interpreter.
goto :fail

:venv_failed
echo uv could not create .venv. Check uv installation, Python 3.12 availability, and network access.
goto :fail

:pip_missing
echo uv is not available and the selected local Python has no pip module.
echo Install uv or recreate the repo-local environment with pip enabled.
goto :fail

:inno_missing
echo Executable build and smoke check passed, but Inno Setup (iscc.exe) is not installed.
echo Install Inno Setup 6, ensure iscc.exe is on PATH, then rerun build_exe.bat.
goto :fail

:inno_failed
echo Inno Setup failed while creating dist\installer\ExpenseTracker-Setup.exe.
goto :fail

:fail
echo Build failed. See the output above for the failing stage.
if /i not "%CI%"=="1" pause
exit /b 1
