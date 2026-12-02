@echo off
rem Loadout starter for Windows. Double-click to run.
rem First run: sets up a private Python environment in .venv, a few minutes, needs internet once.
rem Later runs: starts Loadout immediately.
setlocal EnableDelayedExpansion
cd /d "%~dp0"

rem 1. Find Python 3.11 or newer.
set "PY="
for %%V in (3.12 3.13 3.14 3.11) do (
  if not defined PY (
    py -%%V -c "import sys" >nul 2>&1 && set "PY=py -%%V"
  )
)
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY goto :nopython

rem 2. Set up the environment when it is missing or the lock file changed.
set "LOCK=requirements\lock.txt"
set "HASH="
for /f "skip=1 delims=" %%H in ('certutil -hashfile "%LOCK%" SHA256 ^| findstr /v "CertUtil"') do if not defined HASH set "HASH=%%H"
for /f "delims=" %%P in ('%PY% -c "import sys; print(sys.version_info[0], sys.version_info[1])"') do set "PYV=%%P"
set "WANT=%HASH% %PYV%"
set "HAVE="
if exist ".venv\.loadout-installed" set /p HAVE=<".venv\.loadout-installed"
if not exist ".venv\Scripts\python.exe" set "HAVE="
if "!HAVE!"=="!WANT!" goto :run
call :setup || exit /b 1

:run
rem 3. Check everything imports, because pythonw has no console and errors would be invisible.
".venv\Scripts\python.exe" -c "import loadout.server, loadout.gui" || goto :failimport
echo.
echo Step 3 of 3: starting Loadout. Its window shows the link and pairing code for your phone.
start "" ".venv\Scripts\pythonw.exe" "%~dp0run.py"
timeout /t 3 >nul
exit /b 0

:setup
echo.
echo First-time setup - only happens once, usually 2-5 minutes. Keep this window open.
echo.
echo Step 1 of 3: creating Loadout's private Python environment...
if exist .venv rmdir /s /q .venv
%PY% -m venv .venv || goto :failvenv
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade pip >nul 2>&1
echo.
echo Step 2 of 3: downloading and installing about 50 packages, around 150 MB.
echo Download progress shows below. Lines starting with "Ignoring" are normal: those are the Mac-only parts.
echo.
rem --require-hashes makes every package match the hash in the lock file, which blocks tampered downloads.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --progress-bar on --require-hashes --no-deps -r "%LOCK%" || goto :failinstall
> ".venv\.loadout-installed" echo !WANT!
echo.
echo Setup complete.
exit /b 0

:nopython
start "" "https://www.python.org/downloads/windows/"
echo.
echo Python 3.11 or newer is needed. Install it from the page that just opened,
echo tick "Add python.exe to PATH", then double-click start.bat again.
pause
exit /b 1

:failvenv
echo.
echo Couldn't create the Python environment.
pause
exit /b 1

:failinstall
echo.
echo Install failed. Check your internet connection and try again.
echo If it keeps failing, send the text above to Claude.
pause
exit /b 1

:failimport
echo.
echo Loadout couldn't start. Delete the .venv folder and double-click start.bat again.
echo If it still fails, send the text above to Claude.
pause
exit /b 1
