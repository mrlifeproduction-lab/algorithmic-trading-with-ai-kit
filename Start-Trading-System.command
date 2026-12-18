#!/bin/bash
# Starts the local web interface of the trading system (it always starts in paper trading).
# Double-click this file. A Terminal window opens: keep it open while you use the page.
# First start: it prepares a private Python environment (.venv) and installs the libraries of the kit.
# This needs internet and a few minutes, one time only.
cd "$(dirname "$0")" || exit 1

pause_and_exit() {
  read -r -p "Press Enter to close this window. " _
  exit 1
}

if [ ! -x ".venv/bin/python" ]; then
  if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 was not found on this computer."
    echo "Install it from https://www.python.org/downloads/ and double-click this file again."
    pause_and_exit
  fi
  echo "First start: preparing a private Python environment. This happens only once."
  if ! python3 -m venv .venv; then
    echo
    echo "The private Python environment could not be created. Read the message above."
    pause_and_exit
  fi
fi
PY=".venv/bin/python"

if ! "$PY" -c "import importlib.util as u,sys; sys.exit(0 if all(u.find_spec(m) for m in ('yaml','pandas','numpy','dotenv','yfinance','matplotlib','requests','pytest')) else 1)" >/dev/null 2>&1; then
  echo "Installing the libraries of the kit. This needs internet and takes a few minutes. It happens only once."
  if ! "$PY" -m pip install -r requirements.txt; then
    echo
    echo "The libraries could not be installed. Check that the computer is connected to the internet."
    echo "Then double-click this file again: it will continue from here."
    echo "If the problem remains, copy the message above into prompt 20.1 of the book «Algorithmic Trading with AI»."
    pause_and_exit
  fi
fi

echo "Starting the trading system interface..."
"$PY" scripts/run_web.py
code=$?
if [ "$code" -ne 0 ]; then
  echo
  echo "The interface stopped with an error (code $code). Read the message above."
  read -r -p "Press Enter to close this window. " _
fi
exit "$code"
