@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python not found. Please install Python 3.10+ first.
    exit /b 1
)

set "ICON_ARG="
if exist "app.ico" set "ICON_ARG=--icon=app.ico"

where pyinstaller >nul 2>nul
if errorlevel 1 goto :try_module

pyinstaller --noconfirm --onefile --windowed --name Dashboard %ICON_ARG% --add-data "ui;ui" --collect-all webview --collect-all pythonnet --collect-all clr_loader --hidden-import clr main.py
goto :check

:try_module
python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PyInstaller is not installed.
    echo Please run: python -m pip install pyinstaller
    echo Optional for smoother rings: python -m pip install pillow
    exit /b 1
)
python -m PyInstaller --noconfirm --onefile --windowed --name Dashboard %ICON_ARG% --add-data "ui;ui" --collect-all webview --collect-all pythonnet --collect-all clr_loader --hidden-import clr main.py

:check
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    exit /b 1
)
if not exist "dist\Dashboard.exe" (
    echo [ERROR] Build finished but dist\Dashboard.exe was not found.
    exit /b 1
)

echo.
echo Build succeeded: dist\Dashboard.exe
endlocal
