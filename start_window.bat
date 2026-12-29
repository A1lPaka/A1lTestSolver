@echo off
rem Запускает программу с окном. Консоль закрывается, программа живёт в трее. Нужен до появления EXE.
rem При первом запуске сам создаёт папку venv и ставит туда библиотеки из requirements.txt.
chcp 65001 >nul
cd /d "%~dp0"
rem Какую программу запустить. start_avatar_editor.bat просит другую
if not defined A1L_PROGRAM set "A1L_PROGRAM=app"

rem Папка venv рядом с проектом: так у автора, её не трогаем
if exist "..\venv\Scripts\pythonw.exe" (
    start "" "..\venv\Scripts\pythonw.exe" -m %A1L_PROGRAM%
    exit /b 0
)

rem installed.txt - копия списка библиотек. Её нет или список изменился: ставим
fc /b requirements.txt venv\installed.txt >nul 2>nul
if not errorlevel 1 if exist "venv\Scripts\pythonw.exe" goto run

if exist "venv\Scripts\python.exe" goto install
set "PY="
py -3.13 -c "" >nul 2>nul
if not errorlevel 1 set "PY=py -3.13"
if not defined PY (
    python -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY goto no_python
echo Первый запуск: готовлю программу.
%PY% -m venv venv
if errorlevel 1 goto failed

:install
echo Ставлю библиотеки. Нужен интернет, это займёт несколько минут. Не закрывайте окно.
"venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-deps -r requirements.txt
if errorlevel 1 goto failed
copy /y requirements.txt venv\installed.txt >nul

:run
start "" "venv\Scripts\pythonw.exe" -m %A1L_PROGRAM%
exit /b 0

:no_python
echo Не найден Python 3.13.
echo Скачайте его с https://www.python.org/downloads/ , установите и запустите этот файл ещё раз.
pause
exit /b 1

:failed
echo.
echo Установить не получилось. Проверьте интернет и запустите этот файл ещё раз.
echo Если не поможет, пришлите автору текст ошибки, который выше.
pause
exit /b 1
