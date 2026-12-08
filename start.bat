@echo off
rem SmartCure one-click launcher.
rem   First run : finds or installs Python and pyserial, writes the config, creates the
rem               database, checks the camera and the Uno (installing the SmartCure
rem               firmware if the Uno still runs the test sketch), then launches.
rem   Later runs: skips setup and launches straight away.
rem   Each start: shows the COM port and camera for a few seconds. Press C to pick
rem               others from a list (connected COM ports, cameras found on the network).
rem   Options   : --setup        redo setup              --check      setup checks only
rem               --flash        upload the Uno firmware  --emulator   run without hardware
rem               --settings     pick the port and camera now   --local  this PC only
rem               --serial COM5  --camera 192.168.137.201  --port 8080  --no-browser
setlocal EnableExtensions

rem ===== Settings: the defaults =================================================
rem Used unless you pick something else at start-up (press C). A pick is remembered
rem until you pick again or change a line below.
rem Serial port of the Arduino Uno barn controller (Device Manager > Ports).
set "SERIAL_PORT=COM10"
rem ESP32-CAM base IP address; the stream is http://<ip>:81/stream.
rem Set to off to run without a camera; leave empty to use config\smartcure.ini.
set "CAMERA=192.168.137.201"
rem Seconds the settings are shown before starting (0 = start straight away).
set "MENU_SECONDS=5"
rem on = phones and other PCs on the same Wi-Fi or this PC's hotspot can open the
rem dashboard (the addresses are shown at start-up); off = this computer only.
set "NETWORK=on"
rem ==============================================================================

title SmartCure
cd /d "%~dp0"
set "SMARTCURE_SERIAL_PORT=%SERIAL_PORT%"
set "SMARTCURE_CAMERA=%CAMERA%"
set "SMARTCURE_MENU_SECONDS=%MENU_SECONDS%"
set "SMARTCURE_NETWORK=%NETWORK%"

echo.
echo   SmartCure - Smart Tobacco Curing Monitoring and Prediction System
echo   =================================================================
echo.

if not exist "scripts\smartcure.py" (
  echo   ERROR  scripts\smartcure.py is missing. Re-copy the full project folder.
  goto :fail
)

call :find_python
if not defined PY call :install_python
if not defined PY goto :no_python

"%PY%" "scripts\smartcure.py" %*
set "RC=%ERRORLEVEL%"
if "%RC%"=="0" exit /b 0
echo   SmartCure stopped because of the error above.
goto :fail


rem ---------------------------------------------------------------------------
:find_python
rem Sets PY to the full path of a Python 3.8+ interpreter, if one exists.
set "PY="
for %%C in ("py -3" "python" "python3") do if not defined PY call :try_python %%~C
for %%V in (313 312 311 310 39 38) do (
  if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe" call :try_python "%LOCALAPPDATA%\Programs\Python\Python%%V\python.exe"
  if not defined PY if exist "%ProgramFiles%\Python%%V\python.exe" call :try_python "%ProgramFiles%\Python%%V\python.exe"
)
exit /b 0

:try_python
rem The Microsoft Store placeholder "python" prints nothing to stdout, so it is skipped.
for /f "usebackq delims=" %%E in (`call %* -c "import sys; assert sys.version_info >= (3, 8); print(sys.executable)" 2^>nul`) do set "PY=%%E"
if defined PY if not exist "%PY%" set "PY="
exit /b 0

:install_python
where winget >nul 2>nul
if errorlevel 1 exit /b 0
echo   Python 3.8 or newer was not found.
echo   Installing Python 3.12 for this user with winget. This happens only once...
echo.
winget install --id Python.Python.3.12 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
echo.
call :find_python
if defined PY echo   Python installed: %PY%
exit /b 0

:no_python
echo   ERROR  Python 3.8 or newer is required and could not be installed automatically.
echo.
echo   1. Download it from https://www.python.org/downloads/
echo   2. In the installer, tick "Add python.exe to PATH".
echo   3. Run start.bat again.
goto :fail

:fail
echo.
pause
exit /b 1
