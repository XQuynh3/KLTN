"""Offline P04 human-review tools: python -m app.v2.review_cli --help."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..main import load_backend_environment

load_backend_environment()

from ..storage import get_json, validate_storage_access
from .api import (p04_workspace_cases, p04_workspace_case, p04_workspace_save_draft,
                  p04_workspace_submit, p04_workspace_comparison, p04_workspace_export_bundle,
                  p04_workspace_import_bundle, p04_workspace_export_annotations,
                  p04_workspace_export_scores, p04_workspace_export_comparisons,
                  p04_workspace_export_all_bundles,
                  save_p04_hrr, REVIEW_WORKSPACE_VERSION)
from .graded_evaluation import SCORER_VERSION
from .schemas import P04Annotation, P04DraftRequest, P04HRR


def _read(path: str):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write_new(path: str, value):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("cases", help="List frozen DEV review cases")
    case = sub.add_parser("case", help="Read one case; reference stays gated until HRR")
    case.add_argument("run_id"); case.add_argument("annotator_id")
    hrr = sub.add_parser("save-hrr", help="Save independent pre-reference rating JSON")
    hrr.add_argument("--input", required=True)
    draft = sub.add_parser("save-draft", help="Persist a versioned annotation draft JSON")
    draft.add_argument("--input", required=True)
    submit = sub.add_parser("submit", help="Score and persist a human annotation JSON")
    submit.add_argument("--input", required=True)
    comparison = sub.add_parser("compare", help="Compare one submitted human annotation with Auto")
    comparison.add_argument("run_id"); comparison.add_argument("annotator_id")
    for command in ("export-annotations", "export-scores", "export-comparisons"):
        exp = sub.add_parser(command)
        exp.add_argument("--output", required=True); exp.add_argument("--annotator-id")
    bundle = sub.add_parser("export-bundle")
    bundle.add_argument("run_id"); bundle.add_argument("--output", required=True)
    bundle_set = sub.add_parser("export-bundle-set", help="Export the five frozen DEV cases and saved reports")
    bundle_set.add_argument("--output", required=True)
    imp = sub.add_parser("import-bundle")
    imp.add_argument("--input", required=True)
    args = parser.parse_args()
    if args.command in {"save-hrr", "save-draft", "submit", "import-bundle"}:
        validate_storage_access()
    if args.command == "cases": result = p04_workspace_cases()
    elif args.command == "case": result = p04_workspace_case(args.run_id, args.annotator_id)
    elif args.command == "save-hrr": result = save_p04_hrr(P04HRR.model_validate(_read(args.input)))
    elif args.command == "save-draft": result = p04_workspace_save_draft(P04DraftRequest.model_validate(_read(args.input)))
    elif args.command == "submit": result = p04_workspace_submit(P04Annotation.model_validate(_read(args.input)))
    elif args.command == "compare": result = p04_workspace_comparison(args.run_id, args.annotator_id)
    elif args.command == "export-annotations": result = p04_workspace_export_annotations(args.annotator_id)
    elif args.command == "export-scores": result = p04_workspace_export_scores(args.annotator_id)
    elif args.command == "export-comparisons": result = p04_workspace_export_comparisons(args.annotator_id)
    elif args.command == "export-bundle": result = p04_workspace_export_bundle(args.run_id)
    elif args.command == "export-bundle-set": result = p04_workspace_export_all_bundles()
    else: result = p04_workspace_import_bundle(_read(args.input))
    if hasattr(args, "output"):
        _write_new(args.output, result)
        print(json.dumps({"written": str(Path(args.output).resolve()), "contract_version": REVIEW_WORKSPACE_VERSION,
                          "scoring_version": SCORER_VERSION}, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
