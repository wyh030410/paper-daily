#!/usr/bin/env bash
#
# paper_daily — cron entry point.
#
# Activates the project's virtualenv, runs ONE digest pass, and tees both
# stdout and stderr into a per-day log file so each step is locatable.
#
# Self-contained on purpose: cron runs with a bare environment (no cwd, a
# minimal PATH), so this script resolves its own location instead of relying
# on the caller's working directory.
#
# Usage:
#   deploy/run.sh                # run_date defaults to today (arXiv announce day)
#   deploy/run.sh 2026-06-15     # backfill an explicit arXiv announcement day
#
# Overridable via environment:
#   PAPER_DAILY_PYTHON   path to the python interpreter (default: <root>/.venv/bin/python)
#   PAPER_DAILY_LOG_DIR  directory for per-day logs       (default: <root>/logs)

# No `-e`: we run python ourselves and want to capture its exit code rather
# than abort the script before logging the "run end" marker.
set -uo pipefail

# --- resolve project root (this script lives in <root>/deploy/) ---
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$PROJECT_ROOT" || { echo "cannot cd to $PROJECT_ROOT" >&2; exit 1; }

# --- config (override via env if your layout differs) ---
PYTHON="${PAPER_DAILY_PYTHON:-$PROJECT_ROOT/.venv/bin/python}"
LOG_DIR="${PAPER_DAILY_LOG_DIR:-$PROJECT_ROOT/logs}"

# UTF-8 mode: the digest + logs are Chinese; this keeps stdout/stderr UTF-8
# even under a C-locale cron shell, so logging never dies on encoding.
export PYTHONUTF8=1

mkdir -p "$LOG_DIR"
# Log file keyed by UTC date so cron-time (UTC) and filename agree.
LOG_FILE="$LOG_DIR/paper-daily-$(date -u +%Y-%m-%d).log"

if [ ! -x "$PYTHON" ]; then
  echo "python interpreter not found/executable: $PYTHON" \
       "(create the venv or set PAPER_DAILY_PYTHON)" >&2
  exit 1
fi

# Everything below is appended to the per-day log (stderr folded into stdout).
{
  echo "===== run start $(date -u +'%FT%TZ') | python=$PYTHON | args=$* ====="
  "$PYTHON" main.py "$@"
  status=$?
  echo "===== run end   $(date -u +'%FT%TZ') | exit=$status ====="
  # Propagate the digest's exit code as the script's exit code, so cron's
  # MAILTO / monitoring can detect a failed run.
  exit $status
} >> "$LOG_FILE" 2>&1
