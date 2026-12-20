@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0quota_timer.py"
) else (
    start "" python "%~dp0quota_timer.py"
)
