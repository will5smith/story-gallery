#!/bin/bash
# Run the Story Gallery front-end E2E suite (Playwright + pytest) against an
# isolated temporary server. Never touches the live server on port 8765 or real data.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv-e2e/bin/python ]; then
  PY="$(command -v python3.15 || command -v python3)"
  "$PY" -m venv .venv-e2e
  .venv-e2e/bin/pip install -q -r requirements-e2e.txt
  .venv-e2e/bin/python -m playwright install chromium
fi
exec .venv-e2e/bin/python -m pytest tests/e2e "$@"
