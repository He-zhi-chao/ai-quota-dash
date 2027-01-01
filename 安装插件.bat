@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where powershell >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PowerShell not found.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-plugin.ps1" -Target all %*
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    echo [ERROR] Plugin installation failed with exit code %RC%.
) else (
    echo [OK] Plugin and global skill installed.
)
if "%~1"=="" pause
endlocal & exit /b %RC%
