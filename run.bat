@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Setting up for first use...
    py -3 -m venv .venv || goto :fail
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
)
start "" ".venv\Scripts\pythonw.exe" main.py
exit /b 0
:fail
echo Setup failed. Install Python 3.10 or newer from python.org and try again.
pause
exit /b 1
