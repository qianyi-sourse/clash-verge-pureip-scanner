@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] Checking PyInstaller...
python -m pip show pyinstaller >nul 2>nul
if not %errorlevel%==0 (
  echo Installing PyInstaller...
  python -m pip install --upgrade pyinstaller
)
echo [2/3] Building PureIP_Studio.exe ...
set "EXTRA_WEB="
if exist "web" set "EXTRA_WEB=--add-data web;web"
python -m PyInstaller --noconfirm --onefile --noconsole --name "PureIP_Studio" ^
  --hidden-import "pure_ip_scanner" ^
  --hidden-import "core" ^
  --hidden-import "core.settings" ^
  --hidden-import "core.notify" ^
  --hidden-import "core.diff" ^
  --hidden-import "core.scoring" ^
  --hidden-import "core.presets" ^
  --hidden-import "core.web_assets" ^
  --add-data "endpoints.json;." %EXTRA_WEB% "pure_ip_studio.py"
if %errorlevel%==0 (
  echo [3/3] Done! Output: "%~dp0dist\PureIP_Studio.exe"
  explorer /select,"%~dp0dist\PureIP_Studio.exe"
) else (
  echo Build failed. Please check the output above.
)
pause
