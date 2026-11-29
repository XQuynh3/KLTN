#!/usr/bin/env bash
set -euo pipefail

SHARE="$(cd "$(dirname "$0")" && pwd)"
PIDDIR="$SHARE/.pids"

stop_one() {
  local name="$1"
  local pidfile="$PIDDIR/$name.pid"
  if [[ ! -f "$pidfile" ]]; then
    echo "$name: not running"
    return
  fi
  local pid
  pid="$(cat "$pidfile")"
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    sleep 0.3
    kill -9 "$pid" 2>/dev/null || true
    echo "$name: stopped ($pid)"
  else
    echo "$name: stale pid"
  fi
  rm -f "$pidfile"
}

stop_one tunnel
stop_one frontend
stop_one backend
rm -f "$SHARE/public_url.txt"
echo "Done."
