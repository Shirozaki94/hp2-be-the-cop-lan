@echo off
cd /d "%~dp0"
rem LAN real: foloseste "HP2 LAN Sync.ini" (host = IP-ul de LAN al gazdei, aceeasi cheie pe ambele PC-uri).
py -3 Mod\trace_hp2_race_setup.py Joc\HP2RampTest.exe --lan-be-the-cop-menu
echo.
echo Jocul s-a inchis (cod %errorlevel%).
pause
