#!/usr/bin/env bash
# Export the full conversation (runs, events, task nodes, artifacts) to
# data/exports/ as JSON + Markdown, for troubleshooting.
#
#   ./scripts/export-conversation.sh                  # latest conversation
#   ./scripts/export-conversation.sh --run <run_id>
#   ./scripts/export-conversation.sh --conversation <id>
set -euo pipefail
cd "$(dirname "$0")/.."

PY=".venv/bin/python"
[ -x "$PY" ] || PY="python3"

exec "$PY" -m app.debug.export "$@"
