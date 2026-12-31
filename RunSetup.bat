@echo off
rem CareerOS one-click setup: unzip the folder, then double-click this file.
rem Installs Python if needed, creates .venv, installs dependencies, starts CareerOS and opens the browser.
title CareerOS setup
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" %*
set "CODE=%ERRORLEVEL%"
echo.
if not "%CODE%"=="0" (
  echo Setup did not finish. Read the message above, fix it, and run RunSetup.bat again.
) else (
  echo Setup finished. You can close this window; CareerOS keeps running in the background.
)
pause
exit /b %CODE%
