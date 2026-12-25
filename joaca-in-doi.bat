@echo off
(
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0joaca-in-doi.ps1"
echo.
pause
exit /b
)
