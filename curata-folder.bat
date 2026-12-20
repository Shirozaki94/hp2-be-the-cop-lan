@echo off
cd /d "%~dp0"
rem Curata folderul: logurile vechi merg in logs\, scripturile si scurtaturile vechi se sterg.
if not exist logs mkdir logs
move /y lan-five-four-*.jsonl logs\ >nul 2>&1
for %%f in (start-be-the-cop-menu.bat start-be-the-cop-lan.bat "HP2 Be the Cop LAN.lnk") do if exist %%f del /q %%f
if exist Mod\__pycache__ rmdir /s /q Mod\__pycache__
if exist tests\__pycache__ rmdir /s /q tests\__pycache__
echo Gata. Logurile sunt in logs\.
pause
