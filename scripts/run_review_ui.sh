#!/usr/bin/env bash
# Start the FastAPI review API and the Vite review board together.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${PROJECT_ROOT}"

PYTHON="${PROJECT_ROOT}/.venv/bin/python"
UVICORN="${PROJECT_ROOT}/.venv/bin/uvicorn"
NPM="$(command -v npm)"

if [[ ! -x "${UVICORN}" ]]; then
  echo "Missing uvicorn. Run: source .venv/bin/activate && pip install -r requirements.txt" >&2
  exit 1
fi

if [[ ! -d "${PROJECT_ROOT}/web/node_modules" ]]; then
  echo "Installing web dependencies…"
  (cd "${PROJECT_ROOT}/web" && "${NPM}" install)
fi

cleanup() {
  if [[ -n "${API_PID:-}" ]]; then kill "${API_PID}" 2>/dev/null || true; fi
  if [[ -n "${WEB_PID:-}" ]]; then kill "${WEB_PID}" 2>/dev/null || true; fi
}
trap cleanup EXIT INT TERM

echo "Starting review API on http://127.0.0.1:8000 …"
"${UVICORN}" review_api:app --app-dir "${PROJECT_ROOT}" --host 127.0.0.1 --port 8000 --reload &
API_PID=$!

echo "Starting review board on http://127.0.0.1:5173 …"
(cd "${PROJECT_ROOT}/web" && "${NPM}" run dev -- --host 127.0.0.1 --port 5173) &
WEB_PID=$!

echo
echo "Open http://127.0.0.1:5173"
echo "API docs http://127.0.0.1:8000/docs"
echo "(Legacy Streamlit UI: streamlit run review_app.py)"
echo
wait
