#!/usr/bin/env bash
# Starts the SpendWise API (port 8000) and web app (port 3000). Ctrl+C stops both.
set -e
cd "$(dirname "$0")"

if [ ! -x backend/.venv/bin/uvicorn ]; then
  echo "Setting up the API (first run)..."
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install -q -r backend/requirements.txt
fi
if [ ! -d frontend/node_modules ]; then
  echo "Installing web app packages (first run)..."
  (cd frontend && npm install)
fi

for port in 8000 3000; do
  if lsof -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is already in use. Stop whatever is using it (or an older SpendWise) and try again."
    exit 1
  fi
done

(cd backend && .venv/bin/uvicorn app.main:app --port 8000) &
API=$!
(cd frontend && npm run dev -- --port 3000) &
WEB=$!
trap 'kill $API $WEB 2>/dev/null' EXIT INT TERM

for i in $(seq 1 60); do
  if curl -s -o /dev/null localhost:3000/login && curl -s -o /dev/null localhost:8000/api/health; then
    echo ""
    echo "SpendWise is running: open http://localhost:3000"
    echo "Press Ctrl+C to stop."
    break
  fi
  sleep 1
done
wait
