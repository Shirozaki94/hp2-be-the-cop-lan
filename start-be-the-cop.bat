@echo off
cd /d "%~dp0"
rem Un singur start: pe un PC sau pe LAN.
rem LAN: "HP2 LAN Sync.ini" facut cu setup-lan-host.bat pe host (aceeasi cheie pe ambele PC-uri).
rem Fara el, sau singur in lobby, jocul merge fara sync.
py -3 Mod\trace_hp2_race_setup.py Joc\HP2RampTest.exe --lan-be-the-cop-menu
echo.
echo Jocul s-a inchis (cod %errorlevel%).
pause
