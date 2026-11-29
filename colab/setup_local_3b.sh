#!/usr/bin/env bash
# Install the pinned local runtime and verify/download weights, without inference.
set -euo pipefail
KL_REPO_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -x "$KL_REPO_DIR/backend/venv/bin/python" ]]; then
  KL_PYTHON="$KL_REPO_DIR/backend/venv/bin/python"
elif [[ -x "$KL_REPO_DIR/backend/.venv/bin/python" ]]; then
  KL_PYTHON="$KL_REPO_DIR/backend/.venv/bin/python"
else
  echo 'No backend/venv or backend/.venv found; create the backend environment first.' >&2
  exit 1
fi
"$KL_PYTHON" -m pip install -r "$KL_REPO_DIR/colab/requirements-local-3b.txt"
exec "$KL_PYTHON" "$KL_REPO_DIR/colab/run_local_3b.py" --download --check "$@"
