@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3.11 -m venv .venv || goto :error
)
.venv\Scripts\python.exe -m pip install --upgrade pip || goto :error
.venv\Scripts\python.exe -m pip install -e ".[dev]" || goto :error
if not exist .env copy .env.example .env >nul
.venv\Scripts\python.exe -m app.main
goto :eof
:error
echo Setup failed. Check Python 3.11+ and your internet connection.
pause
