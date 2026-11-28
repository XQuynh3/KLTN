"""Run the post-generation evaluator: python -m app.v2.auto_pilot_cli RUN_ID"""
import argparse
import json

# Apply the same backend .env and process-environment precedence as the API.
from ..main import load_backend_environment

load_backend_environment()

from .auto_pilot import auto_comparison_template, evaluate_run, human_review_template, replay_cached_report


def main():
    parser = argparse.ArgumentParser(description="Retrospective DEV-only Auto evaluator for a saved summary")
    parser.add_argument("run_id", nargs="?")
    parser.add_argument("--replay-report", help="Replay cached extraction claims offline from an earlier JSON report")
    parser.add_argument("--output", help="Optional JSON output path; report is also stored by backend")
    parser.add_argument("--review-output", help="Optional companion JSON with blank fields for two human reviewers")
    parser.add_argument("--comparison-output", help="Optional separate Auto claims/evidence comparison JSON")
    args = parser.parse_args()
    if bool(args.run_id) == bool(args.replay_report):
        parser.error("provide exactly one of run_id or --replay-report")
    report = replay_cached_report(args.replay_report) if args.replay_report else evaluate_run(args.run_id)
    encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as stream:
            stream.write(encoded + "\n")
    if args.review_output:
        review = human_review_template(report)
        with open(args.review_output, "w", encoding="utf-8") as stream:
            json.dump(review, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    if args.comparison_output:
        comparison = auto_comparison_template(report)
        with open(args.comparison_output, "w", encoding="utf-8") as stream:
            json.dump(comparison, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    print(encoded)


if __name__ == "__main__":
    main()
