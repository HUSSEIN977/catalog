@echo off
setlocal
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo The Y1 Simulator needs a local Python environment. Follow the setup steps in README.md.
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0Y1 SIMULATOR\main.py"
