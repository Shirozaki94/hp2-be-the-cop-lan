@echo off
cd /d "%~dp0"
py -3 Mod\trace_hp2_race_setup.py Joc\HP2RampTest.exe --lan-be-the-cop-menu --lan-sync-settings fara-sync.ini
echo.
echo Jocul s-a inchis (cod %errorlevel%).
pause
