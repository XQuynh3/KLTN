"""Offline P04-graded-v2 scorer adapter; uses the same core as the API.

Input JSON: {"reference": P04Reference, "annotation": P04Annotation}.
Parity with the canonical upstream score_evaluation.py is unverified because
that script was not present in the supplied workspace.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .graded_evaluation import score_evaluation


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSON file containing reference and annotation")
    parser.add_argument("--output", type=Path, help="Write score JSON to this path; stdout otherwise")
    args = parser.parse_args(argv)
    data = json.loads(args.input.read_text(encoding="utf-8"))
    result = score_evaluation(data["reference"], data["annotation"], hrr=data.get("hrr"))
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8")
    else:
        sys.stdout.write(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
