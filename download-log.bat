@echo off
cd /d "%~dp0"
rem Pe PC: primeste logurile laptopului in logs\laptop. Pe laptop porneste upload-log.bat.
py -3 Mod\log_transfer.py download
echo.
pause
