@echo off
rem Double-click to open the Loji control window.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Loji is not set up in this folder yet. See Setup in README.md.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m clients.control
