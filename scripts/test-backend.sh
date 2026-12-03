#!/usr/bin/env bash
# Run backend contract tests. Run from repo root.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1091
[ -d .venv ] && source .venv/bin/activate || true
export PYTHONPATH=.
pytest app/tests -q
