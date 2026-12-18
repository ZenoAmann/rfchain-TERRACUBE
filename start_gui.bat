@echo off
rem Starts the RF chain GUI with the environment created by install.bat
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" rfchain_gui.py
) else (
  echo .venv not found: run install.bat first ^(or start from your own environment: python rfchain_gui.py^)
  pause
  exit /b 1
)
if errorlevel 1 pause
