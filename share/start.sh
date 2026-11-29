#!/usr/bin/env bash
# Simplest online share: BE + FE (API proxied) + 1 Cloudflare quick tunnel.
set -euo pipefail

PROFILE="web"
if [[ "${1:-}" == "--local-3b" ]]; then
  PROFILE="local-3b"
  shift
fi
if [[ $# -ne 0 ]]; then
  echo 'Usage: bash share/start.sh [--local-3b]' >&2
  exit 1
fi

SHARE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SHARE/.." && pwd)"
PIDDIR="$SHARE/.pids"
LOGDIR="$SHARE/logs"
BIN="$SHARE/bin"
mkdir -p "$PIDDIR" "$LOGDIR" "$BIN"

BE_PORT="${BE_PORT:-8000}"
FE_PORT="${FE_PORT:-5173}"

need() { command -v "$1" >/dev/null 2>&1 || { echo "Missing: $1"; exit 1; }; }

ensure_cloudflared() {
  if command -v cloudflared >/dev/null 2>&1; then
    echo "$(command -v cloudflared)"
    return
  fi
  if [[ -x "$BIN/cloudflared" ]]; then
    echo "$BIN/cloudflared"
    return
  fi
  echo "Downloading cloudflared into share/bin ..."
  local url="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
  curl -fsSL -o "$BIN/cloudflared" "$url"
  chmod +x "$BIN/cloudflared"
  echo "$BIN/cloudflared"
}

is_running() {
  local pidfile="$1"
  [[ -f "$pidfile" ]] || return 1
  local pid
  pid="$(cat "$pidfile")"
  kill -0 "$pid" 2>/dev/null
}

wait_http() {
  local url="$1"
  local name="$2"
  local i
  for i in $(seq 1 40); do
    if curl -fsS -o /dev/null "$url" 2>/dev/null; then
      echo "$name ready"
      return 0
    fi
    sleep 0.5
  done
  echo "$name did not become ready: $url"
  exit 1
}

if is_running "$PIDDIR/backend.pid" || is_running "$PIDDIR/frontend.pid" || is_running "$PIDDIR/tunnel.pid"; then
  echo "Already running. Use: $SHARE/stop.sh"
  exit 1
fi

need curl
need python3
if [[ -x "$ROOT/backend/venv/bin/python" ]]; then
  BE_PYTHON="$ROOT/backend/venv/bin/python"
elif [[ -x "$ROOT/backend/.venv/bin/python" ]]; then
  BE_PYTHON="$ROOT/backend/.venv/bin/python"
else
  echo 'Missing backend/venv or backend/.venv — create venv + pip install first'
  exit 1
fi
[[ -d "$ROOT/frontend/node_modules" ]] || { echo "Missing frontend/node_modules — run npm ci in frontend/"; exit 1; }
[[ -f "$ROOT/backend/.env" ]] || cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"

if [[ "$PROFILE" == "local-3b" ]]; then
  echo 'Checking pinned 3B runtime/model (no inference) ...'
  "$BE_PYTHON" "$ROOT/colab/run_local_3b.py" --check
fi

CF="$(ensure_cloudflared)"

echo "Starting backend :$BE_PORT ..."
(
  cd "$ROOT/backend"
  if [[ "$PROFILE" == "local-3b" ]]; then
    exec "$BE_PYTHON" "$ROOT/colab/run_local_3b.py" --port "$BE_PORT"
  fi
  exec "$BE_PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$BE_PORT"
) >"$LOGDIR/backend.log" 2>&1 &
echo $! >"$PIDDIR/backend.pid"

wait_http "http://127.0.0.1:$BE_PORT/docs" "backend"

echo "Starting frontend :$FE_PORT (API proxied) ..."
(
  cd "$ROOT/frontend"
  # Empty base URL => browser calls /api on the same host (tunnel URL).
  export VITE_API_BASE_URL=
  exec ./node_modules/.bin/vite --config "$ROOT/frontend/vite.share.config.ts" --host 127.0.0.1 --port "$FE_PORT"
) >"$LOGDIR/frontend.log" 2>&1 &
echo $! >"$PIDDIR/frontend.pid"

wait_http "http://127.0.0.1:$FE_PORT/" "frontend"

echo "Starting Cloudflare quick tunnel ..."
: >"$LOGDIR/tunnel.log"
(
  exec "$CF" tunnel --url "http://127.0.0.1:$FE_PORT"
) >"$LOGDIR/tunnel.log" 2>&1 &
echo $! >"$PIDDIR/tunnel.pid"

PUBLIC_URL=""
for i in $(seq 1 30); do
  PUBLIC_URL="$(grep -Eo 'https://[a-zA-Z0-9.-]+\.trycloudflare\.com' "$LOGDIR/tunnel.log" | head -n1 || true)"
  if [[ -n "$PUBLIC_URL" ]]; then
    break
  fi
  sleep 0.5
done

echo
if [[ -n "$PUBLIC_URL" ]]; then
  echo "Share this URL:"
  echo "  $PUBLIC_URL"
  echo "$PUBLIC_URL" >"$SHARE/public_url.txt"
else
  echo "Tunnel started but URL not parsed yet. Check: $LOGDIR/tunnel.log"
fi
echo
echo "Logs: $LOGDIR/"
echo "Stop: $SHARE/stop.sh"
