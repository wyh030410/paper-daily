@echo off
rem Daily run for Windows Task Scheduler: runs the digest once and appends
rem the output to logs\YYYY-MM-DD.log (same idea as deploy/run.sh on Linux).
cd /d "%~dp0"
if not exist logs mkdir logs
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set TODAY=%%i
set LOG=logs\%TODAY%.log

echo ===== run start %DATE% %TIME% ===== >> "%LOG%"
".venv\Scripts\python.exe" main.py >> "%LOG%" 2>&1
echo ===== run end exit=%ERRORLEVEL% ===== >> "%LOG%"
