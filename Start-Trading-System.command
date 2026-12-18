#!/bin/bash
# Starts the local web interface of the trading system (it always starts in paper trading).
# Double-click this file. A Terminal window opens: keep it open while you use the page.
cd "$(dirname "$0")" || exit 1

if [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="python3"
else
  echo "Python 3 was not found on this computer."
  echo "Install it from https://www.python.org/downloads/ and double-click this file again."
  read -r -p "Press Enter to close this window. " _
  exit 1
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
