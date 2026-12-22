@echo off
cd /d "%~dp0"
rem Pe laptop: trimite logurile la PC, prin retea. Pe PC porneste download-log.bat.
py -3 Mod\log_transfer.py upload
echo.
pause
