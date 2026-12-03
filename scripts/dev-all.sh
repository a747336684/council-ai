#!/usr/bin/env bash
# Start backend + frontend together.
#
# Usage (from repo root):
#   ./scripts/dev-all.sh
#   bash scripts/dev-all.sh
#
# Backend:  http://127.0.0.1:8000/healthz
# Frontend: http://localhost:5173  (Vite proxies /api + /healthz → :8000)
#
# Ctrl+C stops both.

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

export PYTHONPATH="$ROOT"
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-$ROOT/.cache/pip}"
export NPM_CONFIG_CACHE="${NPM_CONFIG_CACHE:-$ROOT/.cache/npm}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  trap - INT TERM EXIT
  echo ""
  echo "[council-ai] stopping..."
  if [[ -n "${FRONTEND_PID}" ]] && kill -0 "${FRONTEND_PID}" 2>/dev/null; then
    kill "${FRONTEND_PID}" 2>/dev/null || true
    # Vite may leave children
    pkill -P "${FRONTEND_PID}" 2>/dev/null || true
    wait "${FRONTEND_PID}" 2>/dev/null || true
  fi
  if [[ -n "${BACKEND_PID}" ]] && kill -0 "${BACKEND_PID}" 2>/dev/null; then
    kill "${BACKEND_PID}" 2>/dev/null || true
    pkill -P "${BACKEND_PID}" 2>/dev/null || true
    wait "${BACKEND_PID}" 2>/dev/null || true
  fi
  echo "[council-ai] stopped."
}
trap cleanup INT TERM EXIT

# ---- backend venv ----
if [[ ! -d .venv ]]; then
  echo "[council-ai] Creating virtualenv .venv ..."
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
echo "[council-ai] Ensuring backend deps ..."
pip install -q --upgrade pip
pip install -q -r app/requirements.txt

# ---- frontend ----
if ! command -v npm >/dev/null 2>&1; then
  echo "[council-ai] ERROR: npm not found. Install Node.js LTS first." >&2
  exit 1
fi
if [[ ! -d web/node_modules ]]; then
  echo "[council-ai] npm install (first run) ..."
  (cd web && npm install)
fi

# Keep backend static fallback in sync with the current UI
mkdir -p web/dist
cp -f web/index.html web/dist/index.html

echo ""
echo "[council-ai] backend  -> http://${HOST}:${PORT}"
echo "[council-ai] frontend -> http://localhost:5173"
echo "[council-ai] open http://localhost:5173 in your browser"
echo "[council-ai] Ctrl+C to stop both"
echo ""

uvicorn app.main:app --reload --host "${HOST}" --port "${PORT}" &
BACKEND_PID=$!

(cd web && npm run dev) &
FRONTEND_PID=$!

# Wait until either process exits
while kill -0 "${BACKEND_PID}" 2>/dev/null && kill -0 "${FRONTEND_PID}" 2>/dev/null; do
  sleep 0.4
done

if ! kill -0 "${BACKEND_PID}" 2>/dev/null; then
  echo "[council-ai] backend exited"
elif ! kill -0 "${FRONTEND_PID}" 2>/dev/null; then
  echo "[council-ai] frontend exited"
fi
