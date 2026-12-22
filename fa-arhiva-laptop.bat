@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fa-arhiva-laptop.ps1"
echo.
pause
