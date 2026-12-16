@echo off
setlocal
set "POPQUIZ_ROOT=%~dp0"
if not exist "%POPQUIZ_ROOT%.venv\Scripts\pythonw.exe" (
    echo PopQuiz's project Python is unavailable. See README.md.
    pause
    exit /b 1
)
start "" /d "%POPQUIZ_ROOT%." "%POPQUIZ_ROOT%.venv\Scripts\pythonw.exe" -B "%POPQUIZ_ROOT%main.py" --connect
