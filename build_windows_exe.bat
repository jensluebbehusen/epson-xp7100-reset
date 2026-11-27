@echo off
setlocal
cd /d "%~dp0"

echo ====================================================================
echo   Baue eigenstaendige Windows-EXE ^(xp7100-reset.exe^) via PyInstaller
echo ====================================================================

where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set "PY_CMD=py -3"
) else (
    set "PY_CMD=python"
)

if not exist ".venv_win\Scripts\python.exe" (
    %PY_CMD% -m venv .venv_win
)

".venv_win\Scripts\python.exe" -m pip install --upgrade pip
".venv_win\Scripts\python.exe" -m pip install -e ".[dev]"

".venv_win\Scripts\pyinstaller.exe" ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --console ^
    --name "xp7100-reset" ^
    --paths "src" ^
    --collect-submodules "epson_usb" ^
    xp7100_reset_app.py

echo.
if exist "dist\xp7100-reset.exe" (
    echo [ERFOLG] Fertige EXE-Datei erstellt unter: dist\xp7100-reset.exe
) else (
    echo [FEHLER] Build fehlgeschlagen.
)
pause
endlocal
