@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-hp2-cop.ps1"
echo.
echo Terminat. Log: setup-log.txt
pause
