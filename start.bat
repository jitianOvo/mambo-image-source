@echo off
setlocal
cd /d "%~dp0"
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0launch.pyw"
    exit /b
)
where py.exe >nul 2>nul
if not errorlevel 1 (
    py -3 "%~dp0app.py"
    if errorlevel 1 pause
    exit /b
)
echo Python 3.9+ with Tkinter is required. Install Python and add it to PATH.
pause
