@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -X utf8 "%~dp0pure_ip_scanner.py" --interactive --install
if errorlevel 1 pause
