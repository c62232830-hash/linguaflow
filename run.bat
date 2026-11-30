@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" goto :launch

echo [LinguaFlow] Поиск Python 3.10+ ...
set "PY="
for %%C in ("py -3.13" "py -3.12" "py -3.11" "python3.13" "python3.12" "python3.11" "python3" "python") do (
    if not defined PY (
        %%~C -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
        if !errorlevel! == 0 set "PY=%%~C"
    )
)
if not defined PY (
    echo.
    echo Python 3.10+ не найден.
    echo Установите Python 3.12 или 3.13 с https://www.python.org/downloads/
    echo и отметьте галочку "Add python.exe to PATH". Затем запустите run.bat снова.
    goto :fail
)
echo [LinguaFlow] Найден: %PY%
echo [LinguaFlow] Создаю виртуальное окружение...
%PY% -m venv .venv || goto :fail
echo [LinguaFlow] Устанавливаю зависимости (первый раз 5-15 минут, ~3 ГБ с CUDA)...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
echo [LinguaFlow] Готово.

:launch
start "" ".venv\Scripts\pythonw.exe" main.py
exit /b 0

:fail
if exist ".venv" if not exist ".venv\Scripts\pythonw.exe" rmdir /s /q ".venv"
echo.
echo Установка не удалась. Подробности выше.
pause
exit /b 1
