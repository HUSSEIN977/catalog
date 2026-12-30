@echo off
setlocal
set "CATALOG_HOME=%~dp0."
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    echo CATALOG needs a local Python environment. Follow the setup steps in README.md.
    pause
    exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0CATALOG\main.py"
