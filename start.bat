@echo off
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Заявки ТСЖ
cd /d "%~dp0"

set "PYTHON_CMD="
where python >nul 2>nul
if not errorlevel 1 set "PYTHON_CMD=python"
if not defined PYTHON_CMD (
  where py >nul 2>nul
  if not errorlevel 1 set "PYTHON_CMD=py -3"
)
if not defined PYTHON_CMD (
  echo.
  echo Python не найден.
  echo Установите Python 3.10 или новее: https://www.python.org/downloads/
  echo При установке отметьте "Add Python to PATH".
  echo.
  pause
  exit /b 1
)

echo Запускаю сервер. Не закрывайте это окно, пока пользуетесь сервисом.
%PYTHON_CMD% app.py --open %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
  echo.
  echo Сервис завершился с ошибкой. Код: %EXIT_CODE%
  echo Проверьте сообщение выше и попробуйте снова.
  echo.
  pause
)
exit /b %EXIT_CODE%
