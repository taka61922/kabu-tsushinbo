#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt
fi

PORT="${PORT:-8080}"
echo "Starting 株式通信簿 (Kabu Tsushinbo) on http://localhost:${PORT}"
exec .venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port "$PORT"
