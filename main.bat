@echo off
setlocal
title Skydive for Windows (E.V.E.)
color 0B
cd /d "%~dp0"

if not defined GEMINI_API_KEY (
    echo [Skydive] GEMINI_API_KEY is not set.
    echo Configure it in Windows Environment Variables, then reopen this launcher.
    echo PowerShell: setx GEMINI_API_KEY "your_api_key"
    pause
    exit /b 1
)

set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
set "PY_EXE="

if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0.venv\Scripts\python.exe"
) else if exist "%~dp0venv\Scripts\python.exe" (
    set "PY_EXE=%~dp0venv\Scripts\python.exe"
) else (
    where py >nul 2>&1 && (
        set "PY_EXE=py"
    ) || (
        set "PY_EXE=python"
    )
)

echo [Skydive] Launching Skydive for Windows...
"%PY_EXE%" -m skydive
if errorlevel 1 (
    echo [Skydive] Stopped with an error. Review the message above.
    pause
)
