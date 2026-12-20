@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Network Switcher - Build

echo [1/5] Checking Python...
where py >nul 2>&1 && (set "PY=py -3") || (set "PY=python")
%PY% --version >nul 2>&1 || (
  echo  Python not found. Install it from python.org and tick "Add to PATH".
  pause & exit /b 1
)

echo [2/5] Installing build tools (pinned versions)...
%PY% -m pip install --upgrade pip >nul
%PY% -m pip install -r requirements-dev.txt || (echo  pip failed & pause & exit /b 1)

echo [3/5] Running tests...
%PY% -m pytest -q || (echo  Tests failed & pause & exit /b 1)

echo [4/5] Building (installer folder + portable exe)...
for /f %%v in ('%PY% tools\make_version_file.py build\version_info.txt') do set "VER=%%v"
set "COMMON=--noconfirm --clean --windowed --uac-admin --name NetworkSwitcher --icon app.ico --add-data app.ico;. --collect-data customtkinter --collect-submodules pystray --version-file build\version_info.txt"
%PY% -m PyInstaller %COMMON% --onedir netswitch.py || (echo  Build failed & pause & exit /b 1)
%PY% -m PyInstaller %COMMON% --onefile --distpath dist-portable --workpath build-portable netswitch.py || (echo  Build failed & pause & exit /b 1)

echo [5/5] Installer...
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if defined ISCC (
  "%ISCC%" /DMyAppVersion=%VER% installer\NetworkSwitcher.iss || (echo  Installer failed & pause & exit /b 1)
  echo.
  echo  Done. Run the installer: dist\NetworkSwitcher-Setup-%VER%.exe
  echo        It installs into Program Files (recommended, safe for "start with Windows").
) else (
  echo  Inno Setup 6 not found ^(https://jrsoftware.org/isinfo.php^) - installer skipped.
  echo  Portable exe: dist-portable\NetworkSwitcher.exe
)
pause
