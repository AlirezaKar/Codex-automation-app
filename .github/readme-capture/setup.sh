#!/usr/bin/env bash
set -euo pipefail
export DASHBOARD_PASSWORD=readme-preview-local-only
export SESSION_SECRET=readme-preview-session-secret-local-only
python -m pip install -r requirements.txt
PYTHONPATH="$PWD" python .github/readme-capture/seed.py
python -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8765 >"$RUNNER_TEMP/preview-dashboard.log" 2>&1 &
curl -fsS --retry 30 --retry-all-errors --retry-delay 1 http://127.0.0.1:8765/login >/dev/null
