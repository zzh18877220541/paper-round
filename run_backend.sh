#!/bin/zsh
# 启动本地后端 + 前端（默认 http://127.0.0.1:8765）
# stderr → out/backend.log，便于事后 tail 排查 500
set -euo pipefail
SCRIPT="${0:A}"
PIPE="${SCRIPT:h}"
LOG="$PIPE/out/backend.log"
mkdir -p "$PIPE/out"
cd "$PIPE/backend"
exec "$PIPE/.venv/bin/python" -m uvicorn main:app --host 127.0.0.1 --port 8765 "$@" 2>&1 | tee -a "$LOG"
