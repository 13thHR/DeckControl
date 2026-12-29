@echo off
REM Freeze the DeckControl PC controller into dist\DeckControl\DeckControl.exe.
REM Bundles the TLS cert and the bundled icon pack so the frozen app always
REM serves an encrypted (wss) link and seeds its icon library on first run.
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python not found on PATH.
  pause & exit /b 1
)

python -m pip install --disable-pip-version-check -q -r requirements.txt pyinstaller || (pause & exit /b 1)

echo Building DeckControl.exe (onedir, windowed)...
python -m PyInstaller --noconfirm --clean --windowed --name DeckControl ^
  --icon "deck_control.ico" ^
  --add-data "cert;cert" ^
  --add-data "bundled_icons;bundled_icons" ^
  --add-data "deck_control.ico;." ^
  --version-file version_info.txt ^
  --hidden-import app.iconres ^
  main.py
if errorlevel 1 (pause & exit /b 1)

echo.
echo Done: dist\DeckControl\DeckControl.exe
echo config\ is created next to the exe on first run (token, layout, icons).
pause