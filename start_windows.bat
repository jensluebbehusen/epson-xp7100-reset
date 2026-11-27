@echo off
setlocal
cd /d "%~dp0"

echo ====================================================================
echo   Epson XP-7100 USB Waste Ink Resetter - Windows Schnellstart
echo ====================================================================

where py >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    set "PY_CMD=py -3"
) else (
    where python >nul 2>nul
    if %ERRORLEVEL% EQU 0 (
        set "PY_CMD=python"
    ) else (
        echo [FEHLER] Python 3 wurde nicht gefunden!
        echo Bitte installiere Python 3.10+ von https://www.python.org/downloads/
        echo ^(Haken bei "Add python.exe to PATH" setzen!^)
        pause
        exit /b 1
    )
)

if not exist ".venv_win\Scripts\python.exe" (
    echo [1/2] Erstelle lokale virtuelle Umgebung ^(.venv_win^)...
    %PY_CMD% -m venv .venv_win
    if %ERRORLEVEL% NEQ 0 (
        echo [FEHLER] Virtuelle Umgebung konnte nicht erstellt werden.
        pause
        exit /b 1
    )
    echo [2/2] Installiere Open-Source-Abhaengigkeiten ^(epson-usb^)...
    ".venv_win\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv_win\Scripts\python.exe" -m pip install -e .
    if %ERRORLEVEL% NEQ 0 (
        echo [FEHLER] Paketinstallation fehlgeschlagen. Pruefe deine Internetverbindung.
        pause
        exit /b 1
    )
)

echo Starte grafische Oberflaeche...
".venv_win\Scripts\python.exe" xp7100_reset_app.py %*
endlocal
