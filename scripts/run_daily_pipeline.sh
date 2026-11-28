#!/usr/bin/env bash
# Wrapper suitable for cron. Resolves the repo root from this script's location
# and appends output to data/logs/pipeline.log.
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PROJECT_ROOT}/.venv/bin/python"
PIPELINE="${PROJECT_ROOT}/pipeline.py"
LOG_DIR="${PROJECT_ROOT}/data/logs"
LOG_FILE="${LOG_DIR}/pipeline.log"

mkdir -p "${LOG_DIR}"
cd "${PROJECT_ROOT}"
exec "${PYTHON}" "${PIPELINE}" >> "${LOG_FILE}" 2>&1
