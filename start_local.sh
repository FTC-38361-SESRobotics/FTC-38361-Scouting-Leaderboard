#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
PORT="${1:-${PORT:-8361}}"

if [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
else
  echo "[ERROR] python3 (3.10+) not found. Please install Python 3 first."
  exit 1
fi

if ! "$PY" -c "import requests, numpy, docx" >/dev/null 2>&1; then
  echo "[Setup] Installing Python dependencies into .venv ..."
  if [ ! -x ".venv/bin/python" ]; then
    "$PY" -m venv .venv
  fi
  PY=".venv/bin/python"
  "$PY" -m pip install -r requirements.txt
fi

echo "Starting FTC Scouting Leaderboard at http://localhost:${PORT} ..."
echo "First run will sync live data from FTCScout API automatically."
exec "$PY" server.py --host 127.0.0.1 --port "${PORT}" --ssl-port 0 --open
