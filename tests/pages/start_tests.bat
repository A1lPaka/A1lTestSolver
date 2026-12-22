@echo off
chcp 866 >nul
title Тесты для агента
cd /d "%~dp0"
set "PORT=8766"
set "ADDR=http://127.0.0.1:%PORT%/index.html"
set "CHROME=C:\Program Files\Google\Chrome\Application\chrome.exe"
if "%~1"=="open" goto open

rem Сервер уже работает - только открываем список
curl -s -f -o nul -m 2 %ADDR%
if not errorlevel 1 goto ready

echo Список тестов откроется в браузере агента: %ADDR%
echo Не закрывайте это окно, пока идёт проверка.
echo Чтобы остановить сервер, закройте окно или нажмите Ctrl+C.
start "" /min "%~f0" open
python -m http.server %PORT% --bind 127.0.0.1
echo.
echo Сервер остановлен.
pause
exit /b

:ready
echo Сервер уже работает. Открываю список в браузере агента.
start "" "%CHROME%" --remote-debugging-port=9223 --user-data-dir="C:\ChromeBotProfile" %ADDR%
timeout /t 4 /nobreak >nul
exit /b

:open
timeout /t 2 /nobreak >nul
start "" "%CHROME%" --remote-debugging-port=9223 --user-data-dir="C:\ChromeBotProfile" %ADDR%
exit
