@echo off
cd /d "%~dp0"
echo === Film Border & B&W Lab Setup ===
python setup_env.py
if errorlevel 1 (
    echo.
    echo Setup failed. Make sure Python 3.10+ is installed and added to PATH.
    pause
    exit /b 1
)
echo.
pause
