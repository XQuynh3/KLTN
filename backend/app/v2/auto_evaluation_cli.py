"""P04 Auto evaluation: python -m app.v2.auto_evaluation_cli RUN_ID [--offline]."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..main import load_backend_environment

load_backend_environment()

from .auto_evaluation import evaluate_batch, evaluate_saved_run, replay_report


def _write_new(path: str, value: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="P04-graded-v2 Auto evaluation of saved English summaries")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id", help="Evaluate one saved backend run")
    source.add_argument("--batch-manifest", help="JSON manifest: {\"run_ids\":[...]}")
    source.add_argument("--replay-report", help="Offline replay from a compatible prior Auto report")
    parser.add_argument("--reference-version")
    parser.add_argument("--offline", action="store_true", help="Use compatible cached responses only")
    parser.add_argument("--output", help="Write a new JSON report; existing files are never overwritten")
    args = parser.parse_args()
    if args.replay_report:
        result = replay_report(args.replay_report)
    elif args.batch_manifest:
        manifest = json.loads(Path(args.batch_manifest).read_text(encoding="utf-8"))
        result = evaluate_batch(manifest.get("run_ids"), offline=args.offline,
                                reference_version=args.reference_version, mode=manifest.get("mode", "strict"))
    else:
        result = evaluate_saved_run(args.run_id, offline=args.offline, reference_version=args.reference_version)
    encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        _write_new(args.output, result)
    print(encoded)


if __name__ == "__main__":
    main()
