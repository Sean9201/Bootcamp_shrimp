@echo off
rem Presentation day: double-click. Builds the page, starts ONE server (http://localhost:8000), warms up YOLO, opens the browser.
rem Share with teammates too:  start-presentation.bat share
cd /d "%~dp0"
if /i "%1"=="share" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-demo.ps1" -Build -Share
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-demo.ps1" -Build
)
pause
