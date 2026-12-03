@echo off
rem One-time setup: register a Windows scheduled task that runs the digest
rem every weekday at 7:00 (local time), then run it once right now.
rem Double-click this file once. To remove the task later, run in PowerShell:
rem   Unregister-ScheduledTask -TaskName "paper-daily"
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [X] .venv not found. Run setup.bat first.
    pause
    exit /b 1
)

echo [1/2] Registering scheduled task "paper-daily" (Mon-Fri 07:00) ...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $a = New-ScheduledTaskAction -Execute '%~dp0run_daily.bat'; $t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday,Tuesday,Wednesday,Thursday,Friday -At 7am; $s = New-ScheduledTaskSettingsSet -StartWhenAvailable; Register-ScheduledTask -TaskName 'paper-daily' -Action $a -Trigger $t -Settings $s -Force | Out-Null; Get-ScheduledTask -TaskName 'paper-daily' | Format-List TaskName,State"
if errorlevel 1 (
    echo [X] Could not register the scheduled task. Copy the error above.
    pause
    exit /b 1
)

echo [2/2] Running the digest once now (takes a minute or two) ...
call "%~dp0run_daily.bat"
echo.
echo ----- log: %LOG% -----
type "%LOG%"
echo.
echo [OK] Done. From now on it runs by itself every weekday at 07:00.
pause
