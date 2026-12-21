#!/usr/bin/env bash
# Run the API and the web app together for local development. Ctrl+C stops both.
#   ./dev.sh            (or: npm start)
# API on http://localhost:8000, web app on http://localhost:5173.
# Change the ports with API_PORT=8100 WEB_PORT=5180 ./dev.sh
set -euo pipefail
cd "$(dirname "$0")"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-5173}"

if [ ! -x backend/.venv/bin/uvicorn ]; then
  echo "Setting up the backend (first run)..."
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install -q -r backend/requirements-dev.txt
fi
if [ ! -d frontend/node_modules ]; then
  echo "Setting up the frontend (first run)..."
  (cd frontend && npm install)
fi
for port in "$API_PORT" "$WEB_PORT"; do
  if ss -ltn 2>/dev/null | grep -q ":$port "; then
    echo "Port $port is already in use. Stop what is using it, or pick another: API_PORT=8100 WEB_PORT=5180 ./dev.sh"
    exit 1
  fi
done

pids=()
stop() { trap - INT TERM EXIT; kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap stop INT TERM EXIT

# Local development only: debug mode allows the built-in dev secrets, M-Pesa is simulated,
# and background jobs run inside the API so no separate worker is needed.
(cd backend && ELIMU_DEBUG="${ELIMU_DEBUG:-true}" ELIMU_MPESA_ENV="${ELIMU_MPESA_ENV:-simulate}" \
  ELIMU_EMBEDDED_WORKER="${ELIMU_EMBEDDED_WORKER:-true}" \
  ELIMU_CORS_ORIGINS="${ELIMU_CORS_ORIGINS:-[\"http://localhost:$WEB_PORT\"]}" \
  exec .venv/bin/uvicorn app.main:app --reload --port "$API_PORT") &
pids+=($!)
(cd frontend && VITE_API_URL="http://localhost:$API_PORT" exec npx vite --port "$WEB_PORT" --strictPort) &
pids+=($!)

echo
echo "  Web app: http://localhost:$WEB_PORT"
echo "  API:     http://localhost:$API_PORT/docs"
echo "  Ctrl+C stops both."
echo
wait -n "${pids[@]}"
