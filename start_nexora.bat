@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo Python not found. Install Python 3.10+ and tick "Add to PATH".
        pause
        exit /b 1
    )
)
"%PY%" -c "import aiogram, dotenv" >nul 2>&1
if errorlevel 1 (
    echo Installing dependencies...
    "%PY%" -m pip install -r requirements.txt
)

echo Making a backup of databases...
"%PY%" tools\backup.py

echo Starting Nexora...
start "Nexora Main" cmd /k call "%PY%" bot.py
timeout /t 2 /nobreak >nul
start "Nexora Pay" cmd /k call "%PY%" pay_bot.py
echo Both bots started.
