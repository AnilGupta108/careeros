@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" ( echo Run INSTALL-CAREEROS.bat first. & pause & exit /b 1 )
".venv\Scripts\python.exe" -m careeros backup
pause
