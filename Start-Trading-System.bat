@echo off
rem Starts the local web interface of the trading system (it always starts in paper trading).
rem Double-click this file. A black window opens: keep it open while you use the page.
rem First start: it prepares a private Python environment (.venv) and installs the libraries of the kit. This needs internet and a few minutes, one time only.
setlocal EnableExtensions
cd /d "%~dp0"
title Trading System - local web interface

if exist ".venv\Scripts\python.exe" goto havevenv

set "BASEPY="
where py >nul 2>nul && set "BASEPY=py -3"
if not defined BASEPY where python >nul 2>nul && set "BASEPY=python"
if not defined BASEPY goto nopython
%BASEPY% -c "import sys" >nul 2>nul
if errorlevel 1 goto nopython

echo First start: preparing a private Python environment. This happens only once.
%BASEPY% -m venv .venv
if errorlevel 1 goto venvfail

:havevenv
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import importlib.util as u,sys; sys.exit(0 if all(u.find_spec(m) for m in ('yaml','pandas','numpy','dotenv','yfinance','matplotlib','requests','pytest')) else 1)" >nul 2>nul
if not errorlevel 1 goto run

echo Installing the libraries of the kit. This needs internet and takes a few minutes. It happens only once.
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 goto pipfail

:run
echo Starting the trading system interface...
"%PY%" scripts\run_web.py
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
  echo.
  echo The interface stopped with an error ^(code %CODE%^). Read the message above.
  pause
)
exit /b %CODE%

:nopython
echo Python was not found on this computer.
echo Install Python 3 from https://www.python.org/downloads/ and tick "Add Python to PATH".
echo Then double-click this file again.
echo.
pause
exit /b 1

:venvfail
echo.
echo The private Python environment could not be created. Read the message above.
echo If you have just installed Python, close this window and double-click this file again.
pause
exit /b 1

:pipfail
echo.
echo The libraries could not be installed. Check that the computer is connected to the internet.
echo Then double-click this file again: it will continue from here.
echo If the problem remains, copy the message above into prompt 20.1 of the book «Algorithmic Trading with AI».
pause
exit /b 1
