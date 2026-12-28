@echo off
rem ── Build the self-contained Windows x64 1.2.1 installer ──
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
rem ExpenseTracker.spec bundles desktop_ui\dist, but that output is a
rem gitignored build artifact. Build the frontend first so a fresh clone
rem produces it here instead of failing deep inside PyInstaller analysis.
where npm >nul 2>nul
if errorlevel 1 goto :frontend_check
pushd desktop_ui
if not exist "node_modules" (
    echo Installing desktop_ui dependencies...
    call npm install --no-audit --no-fund
    if errorlevel 1 (
        popd
        goto :npm_failed
    )
)
echo Building desktop_ui frontend...
call npm run build
if errorlevel 1 (
    popd
    goto :npm_failed
)
popd

:frontend_check
if not exist "desktop_ui\dist\index.html" goto :frontend_missing

"%PYTHON%" -m PyInstaller --noconfirm --clean ExpenseTracker.spec
if errorlevel 1 (
    echo Build failed - see the output above.
    goto :fail
)
dist\ExpenseTracker\ExpenseTracker.exe --smoke
if errorlevel 1 goto :fail
dist\ExpenseTracker\ExpenseTracker.exe --ocr-smoke
if errorlevel 1 goto :fail
rem The Inno Setup installer does not add itself to PATH.
where iscc >nul 2>nul
if errorlevel 1 set "PATH=%PATH%;%ProgramFiles(x86)%\Inno Setup 6"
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

:npm_failed
echo npm failed while building the desktop_ui frontend. See the output above.
goto :fail

:frontend_missing
echo ERROR: frontend build did not produce desktop_ui\dist\index.html.
echo The PyInstaller spec bundles desktop_ui\dist, which is a gitignored build artifact.
echo Install Node.js so npm is on PATH, or run "cd desktop_ui && npm install && npm run build", then retry.
goto :fail

:inno_missing
echo Inno Setup (iscc.exe) is not installed - skipping the installer stage.
echo The launcher bundle in dist\ExpenseTracker is complete; install Inno Setup 6
echo and rerun build_exe.bat to produce dist\installer\ExpenseTracker-Setup.exe.
if /i not "%CI%"=="1" pause
exit /b 0

:inno_failed
echo Inno Setup failed while creating dist\installer\ExpenseTracker-Setup.exe.
goto :fail

:fail
echo Build failed. See the output above for the failing stage.
if /i not "%CI%"=="1" pause
exit /b 1

