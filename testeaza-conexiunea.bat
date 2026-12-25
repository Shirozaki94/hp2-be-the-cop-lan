@echo off
cd /d "%~dp0"
rem Pe ambele PC-uri, cu jocul inchis: verifica daca mod-urile se vad intre ele, pe router sau pe Radmin.
py -3 Mod\lan_tools.py test
echo.
pause
