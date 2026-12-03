@echo off
setlocal
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    echo [MediaFlow] Creating virtual environment...
    python -m venv venv
    if errorlevel 1 (
        echo [MediaFlow] Failed to create virtual environment. Ensure Python 3.11+ is on PATH.
        pause
        exit /b 1
    )
)

"venv\Scripts\python.exe" -c "import flask, yt_dlp" >nul 2>&1
if errorlevel 1 (
    echo [MediaFlow] Installing dependencies...
    "venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [MediaFlow] Failed to install dependencies.
        pause
        exit /b 1
    )
)

echo [MediaFlow] Starting server at http://127.0.0.1:5000 ...
start "" "http://127.0.0.1:5000"
"venv\Scripts\python.exe" app.py
pause
