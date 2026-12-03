#!/usr/bin/env bash
# Start the Vite dev server. Run from repo root.
set -euo pipefail
cd "$(dirname "$0")/../web"

if [ ! -d node_modules ]; then
  npm install
fi
npm run dev
