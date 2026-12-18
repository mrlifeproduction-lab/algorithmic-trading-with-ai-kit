@echo off
rem Starts the local web interface of the trading system (it always starts in paper trading).
rem Double-click this file. A black window opens: keep it open while you use the page.
setlocal
cd /d "%~dp0"
title Trading System - local web interface

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo Python was not found on this computer.
  echo Install Python 3 from https://www.python.org/downloads/ and tick "Add Python to PATH".
  echo Then double-click this file again.
  echo.
  pause
  exit /b 1
)

echo Starting the trading system interface...
%PY% scripts\run_web.py
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
  echo.
  echo The interface stopped with an error ^(code %CODE%^). Read the message above.
  pause
)
exit /b %CODE%
