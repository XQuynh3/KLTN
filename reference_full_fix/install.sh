#!/usr/bin/env bash
set -euo pipefail
fix_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_dir="$(cd -- "$fix_dir/.." && pwd)"
if [[ -x "$repo_dir/backend/venv/bin/python" ]]; then
  kl_python="$repo_dir/backend/venv/bin/python"
elif [[ -x "$repo_dir/backend/.venv/bin/python" ]]; then
  kl_python="$repo_dir/backend/.venv/bin/python"
else
  echo 'Place reference_full_fix/ inside KLTN, alongside backend/ and frontend/.'
  exit 1
fi
exec "$kl_python" "$fix_dir/install.py" --repo "$repo_dir" "$@"
