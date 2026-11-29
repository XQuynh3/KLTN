"""Create/reuse the host's evaluator key; --show reveals only that key locally."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.evaluator_setup import ensure_evaluator_key  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / "backend" / ".env")
    parser.add_argument("--show", action="store_true", help="Show the evaluator key on the host terminal.")
    args = parser.parse_args(argv)
    key = ensure_evaluator_key(args.env_file)
    print("Evaluator access is configured on this host.", flush=True)
    if args.show:
        print("Evaluator key (enter this in Page 4): " + key, flush=True)
    else:
        print("Use --show locally to view the evaluator key.", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, UnicodeError) as exc:
        print(f"Evaluator setup failed: {type(exc).__name__}. Check backend/.env access and encoding.", file=sys.stderr)
        raise SystemExit(1)
