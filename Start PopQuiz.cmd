@echo off
setlocal
set "POPQUIZ_ROOT=%~dp0"
if not exist "%POPQUIZ_ROOT%.venv\Scripts\pythonw.exe" goto missing_python
"%POPQUIZ_ROOT%.venv\Scripts\python.exe" --version >nul 2>&1
if errorlevel 1 goto missing_python
start "" /d "%POPQUIZ_ROOT%." "%POPQUIZ_ROOT%.venv\Scripts\pythonw.exe" -B "%POPQUIZ_ROOT%main.py"
exit /b

:missing_python
echo PopQuiz's project Python is unavailable. See the setup steps in README.md.
pause
exit /b 1
