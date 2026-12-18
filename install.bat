@echo off
rem First-time setup: creates a private Python environment (.venv) and installs the packages.
cd /d "%~dp0"
echo Creating the Python environment in %CD%\.venv ...
py -3.12 -m venv .venv 2>nul || py -m venv .venv || python -m venv .venv
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo ERROR: Python was not found. Install Python 3.12 first ^(see docs\INSTALL.md, step 1^).
  pause
  exit /b 1
)
echo Installing the packages ^(a few minutes^)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo ERROR during the installation: check the internet connection and run install.bat again.
  pause
  exit /b 1
)
echo.
echo Installation finished. Start the program with start_gui.bat
pause
