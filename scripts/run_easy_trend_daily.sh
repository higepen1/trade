#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="/Users/hanamizuki/Projects/trade"
LOG_DIR="${PROJECT_DIR}/logs"
LOG_FILE="${LOG_DIR}/easy_trend_daily.log"
PYENV_PYTHON="/Users/hanamizuki/.pyenv/versions/3.11.8/bin/python3"

mkdir -p "${LOG_DIR}"
cd "${PROJECT_DIR}"

export PATH="/Users/hanamizuki/.pyenv/versions/3.11.8/bin:/Users/hanamizuki/.pyenv/shims:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

if [ -f ".env" ]; then
  set -a
  # shellcheck disable=SC1091
  . ".env"
  set +a
fi

# launchd実行時刻18:30に合わせたデータ確定判定時刻(JST)。.envで設定済みならそちらを優先。
export EASY_TREND_DATA_READY_HOUR_JST="${EASY_TREND_DATA_READY_HOUR_JST:-18}"

if [ -d ".venv" ]; then
  # shellcheck disable=SC1091
  . ".venv/bin/activate"
elif [ -d "venv" ]; then
  # shellcheck disable=SC1091
  . "venv/bin/activate"
fi

if [ -x "${PYENV_PYTHON}" ]; then
  PYTHON_BIN="${PYENV_PYTHON}"
else
  PYTHON_BIN="$(command -v python3)"
fi

{
  echo "===== Easy Trend daily start $(date '+%Y-%m-%d %H:%M:%S') ====="
  echo "python: ${PYTHON_BIN}"
  "${PYTHON_BIN}" run_easy_trend_daily_and_notify.py
  echo "===== Easy Trend daily done  $(date '+%Y-%m-%d %H:%M:%S') ====="
} >> "${LOG_FILE}" 2>&1
