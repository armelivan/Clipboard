#!/usr/bin/env bash
# Legacy Streamlit review UI. Prefer ./scripts/run_review_ui.sh.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${PROJECT_ROOT}"
exec "${PROJECT_ROOT}/.venv/bin/streamlit" run "${PROJECT_ROOT}/review_app.py" --server.headless true
