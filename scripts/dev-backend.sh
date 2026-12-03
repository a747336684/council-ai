#!/usr/bin/env bash
# Start the FastAPI backend (dev, auto-reload). Run from repo root.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q -r app/requirements.txt

export PYTHONPATH=.
uvicorn app.main:app --reload --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
