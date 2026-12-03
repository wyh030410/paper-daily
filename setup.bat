@echo off
rem One-click local setup for Windows: create venv, install deps, run tests.
rem Double-click this file, or run it from PowerShell with:  .\setup.bat
cd /d "%~dp0"

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
    echo [X] Need Python 3.11 or newer on PATH. Current:
    python --version
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating virtual environment in .venv ...
    python -m venv .venv
    if errorlevel 1 ( echo [X] venv creation failed & pause & exit /b 1 )
) else (
    echo [1/3] .venv already exists, reusing it
)

echo [2/3] Installing dependencies ...
".venv\Scripts\python.exe" -m pip install -e ".[dev,web]"
if errorlevel 1 ( echo [X] install failed & pause & exit /b 1 )

echo [3/3] Running tests ...
".venv\Scripts\python.exe" -m pytest -q
if errorlevel 1 ( echo [X] tests failed & pause & exit /b 1 )

echo.
echo [OK] Setup finished. Next: fill in .env and config\onboarding.yaml, then run
echo      .venv\Scripts\python.exe scripts\add_users.py
echo      .venv\Scripts\python.exe main.py
pause
