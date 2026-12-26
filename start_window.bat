@echo off
rem Запускает программу с окном. Консоль сразу закрывается, программа живёт в трее. Нужен до появления EXE.
chcp 65001 >nul
cd /d "%~dp0"
if not exist "..\venv\Scripts\pythonw.exe" (
    echo Не найден Python: ..\venv\Scripts\pythonw.exe
    pause
    exit /b 1
)
start "" "..\venv\Scripts\pythonw.exe" -m app
