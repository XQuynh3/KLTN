from __future__ import annotations

import hmac
import csv
import io
import json
import os
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from threading import Lock

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from ..analytics import compute_kpis
from ..storage import get_json, list_json, list_json_with_ids, new_id, put_json, validate_storage_access
from .analytics import create_snapshot, digest, load_snapshot, frozen_source, prepared_views, source_digest
from .evaluation import compute, agreement
from .graded_evaluation import (score_evaluation, GradedEvaluationError, SCORER_VERSION,
                                numerical_reference_conflicts)
from .auto_evaluation import AUTO_REPORT_VERSION, _reference as validate_auto_reference, evaluate_saved_run, evaluate_batch
from .auto_pilot import _references as auto_reference_tables
from .auto_jobs import enqueue_auto, latest_auto_state
from .generation import generate, method_manifest
from .catalogue import catalogue, resolve
from .schemas import (AnalyticsRequest, AnalyticsResponse, Annotation, BenchmarkRequest, CatalogueResponse,
                      EvaluationReference, P04Annotation, P04Reference, P04HRR, P04AutoProposal,
                      P04DraftRequest, P04RetrospectiveDevAdoptionRequest, PrepareExperimentRequest,
                      Protocol, RunResponse, Snapshot, SummaryRequest)

router = APIRouter(prefix="/api", tags=["Backend v2"])
_SUMMARY_JOB_LOCK = Lock()
_SUMMARY_STALE_SECONDS = 20 * 60


def evaluator_access(x_evaluator_key: str | None = Header(default=None)):
    expected = os.getenv("EVALUATOR_API_KEY", "")
    if not expected:
        raise HTTPException(503, detail={"code": "EVALUATOR_NOT_CONFIGURED"})
    if not x_evaluator_key or not hmac.compare_digest(x_evaluator_key.encode(), expected.encode()):
        raise HTTPException(403, detail={"code": "EVALUATOR_ACCESS_REQUIRED"})


evaluator = APIRouter(prefix="/evaluations", tags=["Evaluator only"], dependencies=[Depends(evaluator_access)])
REVIEW_WORKSPACE_VERSION = "p04-human-review-workspace-v1"
CLAIM_ALIGNMENT_POLICY_VERSION = "p04-claim-alignment-boundary-normalization-v1"
_SENTENCE_FINAL_PUNCTUATION = frozenset(".!?。！？")
REVIEW_METRIC_CATALOGUE = {
    "GC": ("Graded Coverage", "sum(EF grade) / (3 × number of EFs)", "0–1 ratio"),
    "IWC": ("Importance Weighted Coverage", "sum(weight × EF grade) / (3 × sum(EF weights))", "0–1 ratio"),
    "SCP": ("Supported Claim Proportion", "supported factual claims / classified factual claims", "0–1 ratio"),
    "UCR": ("Unsupported Claim Rate", "unsupported factual claims / classified factual claims", "0–1 ratio"),
    "CR": ("Contradiction Rate", "contradicted factual claims / classified factual claims", "0–1 ratio"),
    "NC": ("Numerical Correctness", "correct quantitative claims / quantitative claims", "0–1 ratio"),
    "SF": ("Scope Fidelity", "in-scope factual claims / assessable factual claims", "0–1 ratio"),
    "EPR": ("Evidence Precision", "supported citation–claim pairs / assessed citation–claim pairs", "0–1 ratio"),
    "ECR": ("Evidence Claim Recall", "factual claims with a supporting attached citation / factual claims", "0–1 ratio"),
    "QC": ("Qualification Coverage", "correct applicable qualifications / applicable qualifications", "0–1 ratio"),
    "QR": ("Question Relevance", "independent human rating", "0–3 scale"),
    "Clarity": ("Clarity", "independent human rating", "0–2 scale"),
    "HRR": ("Human Rating Reliability", "independent pre-reference rating", "1–5 scale"),
}


def _unique_auto_reports(records: list[dict]) -> list[dict]:
    """Collapse report-file aliases to their canonical persisted evaluation IDs."""
    unique: dict[str, dict] = {}
    for record in records:
        evaluation_id = record.get("evaluation_id")
        if not isinstance(evaluation_id, str) or not evaluation_id:
            continue
        if evaluation_id not in unique:
            try:
                unique[evaluation_id] = get_json("auto_evaluations_v2", evaluation_id)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
                unique[evaluation_id] = record
    return sorted(unique.values(), key=lambda item: (item.get("created_at", ""), item.get("evaluation_id", "")))


def _pilot_case_refs():
    return [r for r in list_json("graded_references_v2")
            if r.get("protocol_version") == "P04-graded-v2" and r.get("split") == "DEV"
            and r.get("reference_status") == "FROZEN"]


def _latest_auto_report(run_id: str, reference: dict):
    try:
        run = get_json("runs_v2", run_id)
        output_hash = digest(run.get("summary") or "")
    except HTTPException:
        return None
    candidates = [r for r in _unique_auto_reports(list_json("auto_evaluations_v2"))
                  if r.get("run_id") == run_id and r.get("auto_evaluation_version") == AUTO_REPORT_VERSION
                  and r.get("snapshot_id") == run.get("snapshot_id")
                  and r.get("source_identity", {}).get("run_id", run_id) == run_id
                  and r.get("source_identity", {}).get("snapshot_hash") == run.get("source_snapshot_hash")
                  and r.get("score", {}).get("scorer_version") == SCORER_VERSION
                  and r.get("execution_status") in ("completed", "partial")
                  and r.get("auto_assessment", {}).get("execution_status", r.get("execution_status")) == r.get("execution_status")
                  and r.get("reference_identity", {}).get("reference_hash") == reference.get("reference_hash")
                  and r.get("source_identity", {}).get("output_hash") == output_hash
                  and not r.get("cache_provenance", {}).get("replay_mode")]
    return max(candidates, key=lambda x: x.get("created_at", "")) if candidates else None


def _latest_human(run_id: str, annotator_id: str | None = None):
    rows = [a for a in list_json("graded_annotations_v2") if a.get("run_id") == run_id
            and a.get("protocol_version") == "P04-graded-v2" and
            (annotator_id is None or a.get("annotator_id") == annotator_id)]
    return max(rows, key=lambda x: (x.get("revision", 1), x.get("created_at", ""))) if rows else None


def _latest_case_human(run: dict, reference: dict | None, annotator_id: str | None = None):
    if reference is None:
        return None
    output_hash = digest(run.get("summary") or "")
    rows = [annotation for annotation in list_json("graded_annotations_v2")
            if annotation.get("run_id") == run.get("run_id")
            and annotation.get("protocol_version") == "P04-graded-v2"
            and (annotator_id is None or annotation.get("annotator_id") == annotator_id)
            and annotation.get("reference_hash") == reference.get("reference_hash")
            and annotation.get("output_hash") == output_hash]
    return max(rows, key=lambda x: (x.get("revision", 1), x.get("created_at", ""))) if rows else None


def _auto_has_independent_submission(report: dict, annotator_id: str | None = None) -> bool:
    identity = report.get("source_identity", {})
    output_hash = identity.get("output_hash")
    reference_hash = report.get("reference_identity", {}).get("reference_hash")
    return any(a.get("run_id") == report.get("run_id") and a.get("output_hash") == output_hash
               and a.get("reference_hash") == reference_hash and a.get("annotation_status") == "complete"
               and a.get("annotation_mode") == "strict" and a.get("submitted_at")
               and (annotator_id is None or a.get("annotator_id") == annotator_id)
               for a in list_json("graded_annotations_v2"))


def _hrr_for(run_id: str, annotator_id: str):
    ident = "hrr_" + digest({"run_id": run_id, "annotator_id": annotator_id})[:16]
    try:
        return get_json("p04_hrr_v2", ident)
    except HTTPException as exc:
        if exc.status_code == 404:
            return None
        raise


def _assisted_auto_exposure(run_id: str, annotator_id: str, reference_version: str,
                            reference_hash: str, output_hash: str, evaluation_id: str | None = None):
    rows = [item for item in list_json("p04_assisted_auto_exposures_v2")
            if item.get("run_id") == run_id and item.get("annotator_id") == annotator_id
            and item.get("reference_version") == reference_version
            and item.get("reference_hash") == reference_hash and item.get("output_hash") == output_hash
            and (evaluation_id is None or item.get("auto_evaluation_id") == evaluation_id)]
    return max(rows, key=lambda item: item.get("attested_at", "")) if rows else None


def _canonical_review_claim(claim: dict, expected_source: dict, output: str, *, owner: str,
                            report: dict) -> dict:
    """Return a claim only when its final span and source identity validate."""
    if owner == "auto":
        raw_span = claim.get("span") if isinstance(claim.get("span"), dict) else {}
        span = raw_span.get("resolved") if isinstance(raw_span.get("resolved"), dict) else raw_span
        source = report.get("source_identity", {})
        source_identity = {"run_id": report.get("run_id"), "snapshot_id": report.get("snapshot_id"),
                           "snapshot_hash": source.get("snapshot_hash"),
                           "output_hash": source.get("output_hash"),
                           "reference_hash": report.get("reference_identity", {}).get("reference_hash")}
    else:
        span = claim
        source_identity = {"run_id": report.get("run_id"), "snapshot_id": expected_source.get("snapshot_id"),
                           "snapshot_hash": report.get("snapshot_hash"),
                           "output_hash": report.get("output_hash"), "reference_hash": report.get("reference_hash")}
    start, end = span.get("start"), span.get("end")
    text = claim.get("text") if isinstance(claim.get("text"), str) else claim.get("quote")
    reason = None
    if source_identity != {key: expected_source.get(key) for key in source_identity}:
        reason = "source_identity_mismatch"
    elif (isinstance(start, bool) or not isinstance(start, int) or isinstance(end, bool)
          or not isinstance(end, int) or start < 0 or end <= start or end > len(output)):
        reason = "canonical_span_invalid"
    elif not isinstance(text, str) or not text:
        reason = "exact_source_text_missing"
    elif output[start:end] != text:
        reason = "canonical_span_text_mismatch"
    normalized_text, normalized_start, normalized_end = _normalize_claim_boundary(text, start, end) if reason is None else (None, None, None)
    return {"claim_id": claim.get("claim_id"), "source_identity": source_identity,
            "text": text, "start": start, "end": end, "classification": claim.get("classification"),
            "normalized_text": normalized_text, "normalized_start": normalized_start,
            "normalized_end": normalized_end, "notes": claim.get("notes", ""),
            "valid": reason is None, "invalid_reason": reason}


def _normalize_claim_boundary(text: str | None, start: int, end: int) -> tuple[str | None, int | None, int | None]:
    """Trim outer whitespace and at most one sentence-final punctuation mark.

    The returned offsets still address the original output. Internal punctuation,
    signs, units, percentages, and wording are left byte-for-byte unchanged.
    """
    if not isinstance(text, str) or not text:
        return None, None, None
    left, right = 0, len(text)
    while left < right and text[left].isspace():
        left += 1
    while right > left and text[right - 1].isspace():
        right -= 1
    if right > left and text[right - 1] in _SENTENCE_FINAL_PUNCTUATION:
        right -= 1
        while right > left and text[right - 1].isspace():
            right -= 1
    normalized = text[left:right]
    return normalized, start + left, start + right


def _claim_alignment_candidates(human_view: dict, auto_views: list[dict]) -> tuple[list[dict], str | None]:
    """Prefer exact source spans, then same-occurrence boundary normalization."""
    eligible = [x for x in auto_views if human_view.get("valid") and x.get("valid")
                and x.get("source_identity") == human_view.get("source_identity")]
    exact = [x for x in eligible if x.get("start") == human_view.get("start")
             and x.get("end") == human_view.get("end") and x.get("text") == human_view.get("text")]
    if exact:
        return exact, "exact"
    normalized = [x for x in eligible if human_view.get("normalized_text")
                  and x.get("normalized_text") == human_view.get("normalized_text")
                  and x.get("normalized_start") == human_view.get("normalized_start")
                  and x.get("normalized_end") == human_view.get("normalized_end")]
    return normalized, "boundary_normalized" if normalized else None


def _run_reference(run_id: str, reference_version: str | None = None):
    run = get_json("runs_v2", run_id)
    snapshot = load_snapshot(run["snapshot_id"])
    refs = _matching_run_references(run, snapshot)
    if reference_version is not None:
        refs = [item for item in refs if item.get("reference_version") == reference_version]
    ref = max(refs, key=lambda x: (x.get("reference_status") == "FROZEN", x.get("created_at", ""))) if refs else None
    return run, ref


def _matching_run_references(run: dict, snapshot: dict):
    identity = snapshot.get("identity", {})
    return [r for r in list_json("graded_references_v2")
            if r.get("protocol_version") == "P04-graded-v2"
            and r.get("snapshot_id") == run.get("snapshot_id")
            and r.get("scenario_id") == run.get("scenario_id") == identity.get("scenario_id")
            and r.get("question_id") == run.get("question_id") == identity.get("question_id")
            and r.get("dataset_hash") == identity.get("dataset_hash")]


def _case_reference_state(run: dict, snapshot: dict):
    refs = _matching_run_references(run, snapshot)
    frozen_dev = [r for r in refs if r.get("split") == "DEV" and r.get("reference_status") == "FROZEN"]
    if frozen_dev:
        return max(frozen_dev, key=lambda x: x.get("created_at", "")), None
    if refs:
        if any(r.get("split") != "DEV" for r in refs):
            return None, "Matching P04 reference is not in the DEV partition."
        return None, "Matching P04 DEV reference is not frozen."
    identity = snapshot.get("identity", {})
    snapshot_refs = [r for r in list_json("graded_references_v2")
                     if r.get("protocol_version") == "P04-graded-v2"
                     and r.get("snapshot_id") == run.get("snapshot_id")]
    if snapshot_refs:
        return None, "P04 reference identity mismatch: scenario, question, or dataset hash does not match this saved run and snapshot."
    return None, (f"No frozen DEV P04 reference matches snapshot {run.get('snapshot_id')} "
                  f"(scenario {identity.get('scenario_id', run.get('scenario_id'))}, "
                  f"question {identity.get('question_id', run.get('question_id'))}).")


def _auto_rating_stage_identity(report):
    judgment = report.get("auto_judgment_log") or {}
    return {"evaluation_id": report.get("evaluation_id"),
            "stage": "auto_semantic_ef_qualification_citation_judgment",
            "prompt_version": judgment.get("prompt_version"),
            "provider": judgment.get("provider"), "model": judgment.get("model")}


def _metric_details(reference, annotation, score, *, identity=None, evidence=None, hrr=None):
    identity = identity or {}
    evidence = evidence or {}
    claims = annotation.get("claims", []) + annotation.get("excluded_claims", [])
    claim_by_id = {c.get("claim_id"): c for c in claims if isinstance(c, dict)}
    ef_rows = []
    for fact in reference.get("expected_facts", []):
        assessment = annotation.get("ef_assessments", {}).get(fact["fact_id"], {})
        grade = assessment.get("grade")
        claim_ids = assessment.get("claim_ids", []) if isinstance(assessment.get("claim_ids"), list) else []
        ef_rows.append({"fact_id": fact["fact_id"], "weight": fact["weight"],
                        "allowed_grades": fact.get("allowed_grades") or [0, 1, 2, 3],
                        "reference_fact": fact,
                        "grade": grade, "status": assessment.get("status", "incomplete"),
                        "reason": assessment.get("reason", ""), "missing_inputs": assessment.get("unresolved_issues", []),
                        "numerator": grade if isinstance(grade, int) and not isinstance(grade, bool) else None,
                        "denominator": 3, "weighted_numerator": fact["weight"] * grade if isinstance(grade, int) and not isinstance(grade, bool) else None,
                        "weighted_denominator": 3 * fact["weight"], "provenance": assessment.get("provenance"),
                        "omission_review": {"status": "confirmed" if assessment.get("omission_confirmed") is True else
                                                       "not_confirmed" if assessment.get("omission_confirmed") is False else "not_recorded",
                                            "full_output_reviewed": assessment.get("omission_confirmed") is not None,
                                            "source_output": annotation.get("source_summary", identity.get("output")),
                                            "source_output_hash": annotation.get("output_hash", identity.get("output_hash")),
                                            "reason": assessment.get("omission_reason") or assessment.get("reason"),
                                            "provenance": assessment.get("omission_provenance") or assessment.get("provenance")},
                        "contributing_claims": [claim_by_id[cid] for cid in claim_ids if cid in claim_by_id],
                        "evidence_refs": fact.get("evidence_refs", []),
                        "evidence": {rid: evidence.get(rid) for rid in fact.get("evidence_refs", []) if rid in evidence}})
    metrics = {}
    is_auto_assessment = identity.get("assessment_source") == "auto" or bool(identity.get("evaluation_id"))
    for key, result in score.get("metrics", {}).items():
        name, formula, scale = REVIEW_METRIC_CATALOGUE.get(key, (key, "See P04 scorer", "protocol-defined"))
        if key in ("SCP", "UCR", "CR"):
            label = {"SCP": "S", "UCR": "U", "CR": "C"}[key]
            claim_ids = [c.get("claim_id") for c in claims if c.get("classification") == label]
        elif key == "NC":
            claim_ids = [c.get("claim_id") for c in claims if c.get("quantitative") is True]
        elif key == "SF":
            claim_ids = [c.get("claim_id") for c in claims if c.get("scope_status") in ("IN", "OUT", "UNASSESSABLE")]
        elif key in ("ECR", "EPR"):
            claim_ids = [c.get("claim_id") for c in claims if c.get("classification") in ("S", "U", "C")]
        else:
            claim_ids = []
        ef_ids = [f["fact_id"] for f in reference.get("expected_facts", [])] if key in ("GC", "IWC") else []
        ql_ids = [q.get("qualification_id") for q in reference.get("required_qualifications", [])
                  if q.get("applicable") is True] if key == "QC" else []
        manual_metric = key in ("QR", "Clarity", "HRR")
        identity_detail = {**identity, "run_id": annotation.get("run_id", identity.get("run_id")),
                           "output_hash": annotation.get("output_hash", identity.get("output_hash")),
                           "annotation_id": annotation.get("annotation_id"),
                           "annotation_revision": annotation.get("revision"),
                           "evaluation_id": identity.get("evaluation_id"),
                           "reference_version": reference.get("reference_version"),
                           "reference_hash": reference.get("reference_hash"),
                           "scorer_version": score.get("scorer_version", SCORER_VERSION),
                           "rubric_version": reference.get("protocol_version"),
                           "alignment_policy_version": CLAIM_ALIGNMENT_POLICY_VERSION}
        rating_source = ("human_hrr_record" if isinstance(hrr, dict) else "human_only_pending") if key == "HRR" else (
            "auto_judgment" if is_auto_assessment else "human_annotation")
        rating_provenance = {"source": rating_source,
            "evaluation_id": identity.get("evaluation_id") if is_auto_assessment else None,
            "annotation_id": annotation.get("annotation_id") if not is_auto_assessment else None,
            "annotation_revision": annotation.get("revision") if not is_auto_assessment else None,
            "stage_identity": identity.get("rating_stage_identity") if is_auto_assessment and key != "HRR" else None,
            "human_only": key == "HRR"}
        metrics[key] = {**result, "metric_id": key, "name": name, "formula": None if manual_metric else formula,
                        "scale": result.get("scale", scale), "source": result.get("source", "shared_p04_scorer"),
                        "identity": identity_detail,
                        "calculation": {"inputs": {"ef_ids": ef_ids, "qualification_ids": ql_ids,
                                                    "claim_ids": claim_ids,
                                                    "ef_details": [x for x in ef_rows if x["fact_id"] in ef_ids],
                                                    "qualifications": {qid: annotation.get("qualification_assessments", {}).get(qid)
                                                                       for qid in ql_ids},
                                                    "qualification_details": [{"requirement": q,
                                                        "assessment": annotation.get("qualification_assessments", {}).get(q.get("qualification_id")),
                                                        "evidence": {rid: evidence.get(rid) for rid in q.get("evidence_refs", []) if rid in evidence}}
                                                        for q in reference.get("required_qualifications", [])
                                                        if q.get("qualification_id") in ql_ids],
                                                    "claims": [claim_by_id[cid] for cid in claim_ids if cid in claim_by_id]},
                                        "numerator": result.get("numerator"), "denominator": result.get("denominator"),
                                        "value": result.get("value"), "status": result.get("status"),
                                        "eligible_population": {"count": result.get("denominator"), "claim_ids": claim_ids,
                                                                "ef_ids": ef_ids, "qualification_ids": ql_ids},
                                        "period": identity.get("scope", {}).get("analysis_period"),
                                        "filters": identity.get("scope", {}).get("filters"),
                                        "unavailable_reason": result.get("reason")},
                        "human_rating_record": {"value": result.get("value"), "scale": result.get("scale"),
                            "recorded_value": hrr.get("rating") if key == "HRR" and isinstance(hrr, dict) else
                                annotation.get({"QR": "question_relevance", "Clarity": "clarity"}.get(key)),
                            # Keep the historical field name for existing bundle consumers;
                            # source and provenance identify Auto vs Human explicitly.
                            "source": rating_source,
                            "rating_provenance": rating_provenance,
                            "rationale": {"status": "not_collected", "reason": "P04 HRR record stores the independent rating but does not define a rationale field."}
                                if key == "HRR" else
                                {"status": "not_collected", "reason": "The current annotation contract does not define a separate rationale field for this rating."}
                            } if manual_metric else None,
                        "assessment_state": {"annotation_status": annotation.get("annotation_status"),
                                             "execution_status": annotation.get("execution_status"),
                                             "claim_processing_complete": annotation.get("claim_processing_complete"),
                                             "segmentation_complete": annotation.get("segmentation_complete")},
                        "reference": {"version": reference.get("reference_version"), "hash": reference.get("reference_hash"),
                                      "evidence_refs": sorted({rid for f in reference.get("expected_facts", []) for rid in f.get("evidence_refs", [])}
                                                               | {rid for q in reference.get("required_qualifications", []) for rid in q.get("evidence_refs", [])})},
                        "reason": result.get("reason") or ("Value unavailable because required review inputs are incomplete."
                            if result.get("value") is None and result.get("status") not in ("not_applicable", "pending") else None)}
    return {"schema_version": "p04-metric-detail-v1", "expected_facts": ef_rows, "metrics": metrics}


@evaluator.get("/graded/workspace/cases")
def p04_workspace_cases(annotator_id: str | None = None):
    # Load each store once. The previous per-run list_json fan-out made this endpoint
    # ~10s and easy to push past the Cloudflare tunnel budget under keystroke spam.
    runs = [run for run in list_json("runs_v2") if run.get("method") in ("B1", "B2", "B3")]
    references = [r for r in list_json("graded_references_v2") if r.get("protocol_version") == "P04-graded-v2"]
    auto_by_id: dict[str, dict] = {}
    for record in list_json("auto_evaluations_v2"):
        evaluation_id = record.get("evaluation_id")
        if isinstance(evaluation_id, str) and evaluation_id:
            auto_by_id[evaluation_id] = record
    auto_reports = list(auto_by_id.values())
    auto_jobs = list_json("auto_evaluation_jobs_v2")
    annotations = [a for a in list_json("graded_annotations_v2") if a.get("protocol_version") == "P04-graded-v2"]
    snapshot_cache: dict[str, dict | None] = {}

    def snapshot_for(snapshot_id: str):
        if snapshot_id not in snapshot_cache:
            try:
                snapshot_cache[snapshot_id] = load_snapshot(snapshot_id)
            except (KeyError, HTTPException):
                snapshot_cache[snapshot_id] = None
        return snapshot_cache[snapshot_id]

    def reference_state(run: dict, snapshot: dict):
        identity = snapshot.get("identity", {})
        refs = [r for r in references
                if r.get("snapshot_id") == run.get("snapshot_id")
                and r.get("scenario_id") == run.get("scenario_id") == identity.get("scenario_id")
                and r.get("question_id") == run.get("question_id") == identity.get("question_id")
                and r.get("dataset_hash") == identity.get("dataset_hash")]
        frozen_dev = [r for r in refs if r.get("split") == "DEV" and r.get("reference_status") == "FROZEN"]
        if frozen_dev:
            return max(frozen_dev, key=lambda x: x.get("created_at", "")), None
        if refs:
            if any(r.get("split") != "DEV" for r in refs):
                return None, "Matching P04 reference is not in the DEV partition."
            return None, "Matching P04 DEV reference is not frozen."
        if any(r.get("snapshot_id") == run.get("snapshot_id") for r in references):
            return None, "P04 reference identity mismatch: scenario, question, or dataset hash does not match this saved run and snapshot."
        return None, (f"No frozen DEV P04 reference matches snapshot {run.get('snapshot_id')} "
                      f"(scenario {identity.get('scenario_id', run.get('scenario_id'))}, "
                      f"question {identity.get('question_id', run.get('question_id'))}).")

    def latest_auto(run: dict, reference: dict):
        output_hash = digest(run.get("summary") or "")
        candidates = [r for r in auto_reports
                      if r.get("run_id") == run.get("run_id") and r.get("auto_evaluation_version") == AUTO_REPORT_VERSION
                      and r.get("snapshot_id") == run.get("snapshot_id")
                      and r.get("source_identity", {}).get("run_id", run.get("run_id")) == run.get("run_id")
                      and r.get("source_identity", {}).get("snapshot_hash") == run.get("source_snapshot_hash")
                      and r.get("score", {}).get("scorer_version") == SCORER_VERSION
                      and r.get("execution_status") in ("completed", "partial")
                      and r.get("auto_assessment", {}).get("execution_status", r.get("execution_status")) == r.get("execution_status")
                      and r.get("reference_identity", {}).get("reference_hash") == reference.get("reference_hash")
                      and r.get("source_identity", {}).get("output_hash") == output_hash
                      and not r.get("cache_provenance", {}).get("replay_mode")]
        return max(candidates, key=lambda x: x.get("created_at", "")) if candidates else None

    def latest_job(run: dict, reference: dict | None):
        output_hash = digest(run.get("summary") or "")
        reference_hash = reference.get("reference_hash") if reference else None
        jobs = [j for j in auto_jobs if j.get("run_id") == run.get("run_id")
                and j.get("output_hash") == output_hash and j.get("reference_hash") == reference_hash]
        if not jobs:
            return None
        visible = []
        for job in jobs:
            if job.get("status") != "completed":
                visible.append({**job, "retryable": job.get("status") == "failed"})
                continue
            linked = auto_by_id.get(job.get("evaluation_id")) if job.get("evaluation_id") else None
            if linked and reference and not linked.get("cache_provenance", {}).get("replay_mode"):
                visible.append(job)
            else:
                visible.append({**job, "status": "failed", "evaluation_id": None,
                                "linked_evaluation_id": job.get("evaluation_id"), "error_type": "StaleAutoJobReport",
                                "blocked_reason": "Saved Auto job is incompatible or missing its report. Retry Auto for this saved run.",
                                "retryable": True})
        return max(visible, key=lambda j: (j.get("created_at", ""), j.get("attempt", 0))) if visible else None

    def latest_human(run: dict, reference: dict | None):
        if reference is None or not annotator_id:
            return None
        output_hash = digest(run.get("summary") or "")
        rows = [a for a in annotations
                if a.get("run_id") == run.get("run_id") and a.get("annotator_id") == annotator_id
                and a.get("reference_hash") == reference.get("reference_hash")
                and a.get("output_hash") == output_hash]
        return max(rows, key=lambda x: (x.get("revision", 1), x.get("created_at", ""))) if rows else None

    cases = []
    for run in runs:
        snapshot = snapshot_for(run["snapshot_id"]) if run.get("snapshot_id") else None
        if snapshot is None:
            ref, blocked_reason = None, f"Saved snapshot {run.get('snapshot_id')} is unavailable."
        else:
            ref, blocked_reason = reference_state(run, snapshot)
        auto = latest_auto(run, ref) if ref else None
        auto_job = latest_job(run, ref)
        human = latest_human(run, ref)
        scenario_id = (snapshot or {}).get("identity", {}).get("scenario_id", run.get("scenario_id"))
        auto_newer = bool(auto_job and (not auto or auto_job.get("updated_at", auto_job.get("created_at", "")) >= auto.get("created_at", "")))
        cases.append({"case_id": scenario_id, "run_id": run["run_id"], "snapshot_id": run.get("snapshot_id"),
                      "scenario_id": scenario_id, "question_id": run.get("question_id"),
                      "question": (snapshot or {}).get("generation_scenario", {}).get("question"),
                      "scope": (snapshot or {}).get("frozen_scope"), "split": ref.get("split") if ref else None,
                      "method": run.get("method"), "provider": run.get("provider"), "model": run.get("model"),
                      "run_status": run.get("status"), "run_error": run.get("error_code"),
                      "run_diagnostics": run.get("error_diagnostics"), "created_at": run.get("created_at", ""),
                      "reference_version": ref.get("reference_version") if ref else "", "reference_hash": ref.get("reference_hash") if ref else "",
                      "discovery_status": "selectable" if ref else "blocked", "blocked_reason": blocked_reason,
                      "auto_status": (auto.get("execution_status", auto.get("status", "unknown")) if auto else auto_job.get("status") if auto_newer else
                                      auto_job.get("status") if auto_job else "blocked" if not ref else "unavailable"),
                      "auto_blocked_reason": (auto_job.get("blocked_reason") if auto_newer and auto_job else blocked_reason if not ref else None),
                      "auto_diagnostic": auto_job.get("blocked_reason") if auto_newer and auto_job else None,
                      "auto_error_type": auto_job.get("error_type") if auto_newer and auto_job else None,
                      "auto_retryable": bool(auto_job.get("retryable")) if auto_newer and auto_job else False,
                      "auto_linked_evaluation_id": auto_job.get("linked_evaluation_id") if auto_newer and auto_job else None,
                      "auto_evaluation_id": auto.get("evaluation_id") if auto else auto_job.get("evaluation_id") if auto_job else None,
                      "human_status": "submitted" if human and human.get("annotation_status") == "complete" else "draft" if human else "not started",
                      "revision": human.get("revision") if human else None})
    cases.sort(key=lambda item: (item.get("created_at", ""), item["run_id"]), reverse=True)
    return {"contract_version": REVIEW_WORKSPACE_VERSION, "protocol_version": "P04-graded-v2", "partition": "DEV", "cases": cases}


@evaluator.get("/graded/workspace/cases/{run_id}")
def p04_workspace_case(run_id: str, annotator_id: str, reference_version: str | None = None):
    run, ref = _run_reference(run_id, reference_version=reference_version)
    if not ref or ref.get("split") != "DEV" or ref.get("reference_status") != "FROZEN":
        raise HTTPException(404, detail={"code": "DEV_FROZEN_REFERENCE_NOT_FOUND"})
    snapshot = load_snapshot(run["snapshot_id"])
    output_hash = digest(run.get("summary") or "")
    hrr = _hrr_for(run_id, annotator_id) if run.get("status") == "completed" else None
    human = _latest_case_human(run, ref, annotator_id)
    case = {"contract_version": REVIEW_WORKSPACE_VERSION, "protocol_version": "P04-graded-v2",
            "case_id": run.get("scenario_id"), "run_id": run_id, "run_status": run.get("status"),
            "run_error": run.get("error_code"), "run_diagnostics": run.get("error_diagnostics"),
            "question_id": run.get("question_id"), "scenario_id": run.get("scenario_id"),
            "question": snapshot.get("generation_scenario", {}).get("question"), "scope": snapshot.get("frozen_scope"),
            "partition": ref.get("split"), "method": run.get("method"), "model": run.get("model"),
            "provider": run.get("provider"), "generation_config": run.get("generation_config") or run.get("config"),
            "output": run.get("summary") or "", "output_hash": output_hash,
            "generator_claims": run.get("claims", []), "references_attached_by_generator": sorted({
                ref_id for c in run.get("claims", []) if isinstance(c, dict)
                for ref_id in c.get("supporting_refs", []) if isinstance(ref_id, str)}),
            "generation_trace": {"prompt": run.get("prompt"), "generation_input": run.get("generation_input"),
                                 "final_request_trace": run.get("final_request_trace"), "experiment_trace": run.get("experiment_trace"),
                                 "operation_history": run.get("operation_history", []),
                                 "trace_status": "complete" if run.get("prompt") and run.get("generation_input") else "historical_inputs_unavailable",
                                 "provider_calls": run.get("provider_calls"), "usage": run.get("usage"),
                                 "generation_config": run.get("generation_config") or run.get("config"),
                                 "retry_policy": (run.get("method_manifest") or {}).get("retry_policy", "unknown")},
            "snapshot_hash": snapshot.get("provenance", {}).get("snapshot_hash"),
            "reference_version": ref.get("reference_version"), "reference_hash": ref.get("reference_hash"),
            "hrr_required": run.get("status") == "completed", "hrr_saved": bool(hrr),
            "human_status": human.get("annotation_status") if human else "not started",
            "human_annotation_status": human.get("annotation_status") if human else None,
            "human_annotation_id": human.get("annotation_id") if human else None,
            "human_revision": human.get("revision") if human else None,
            "human_annotation_mode": human.get("annotation_mode") if human else None,
            "latest_strict_annotation_id": next((a.get("annotation_id") for a in sorted(
                [a for a in list_json("graded_annotations_v2") if a.get("run_id") == run_id
                 and a.get("annotator_id") == annotator_id and a.get("annotation_mode") == "strict"
                 and a.get("reference_hash") == ref.get("reference_hash") and a.get("output_hash") == output_hash],
                key=lambda a: a.get("created_at", ""), reverse=True)), None),
            "human_score": human.get("score") if human else None,
            "human_score_detail": human.get("score_detail") if human else None}
    if run.get("status") != "completed":
        case.update(reference=None, evidence=[], auto=None, auto_status="blocked_by_generation_failure",
                    hrr_required=False, output_status="failed")
        return case
    if not hrr:
        case.update(reference=None, evidence=[], auto=None, generation_trace=None, auto_status="hidden_until_independent_submission",
                    hrr_gate="Submit independent HRR after reading the original output to unlock reference and evidence.")
        return case
    case["reference"] = ref
    case["evidence"] = _bundle_evidence(snapshot, ref, run)
    exposure_saved = bool(human and any(x.get("run_id") == run_id and x.get("annotator_id") == annotator_id
                                        and x.get("annotation_id") == human.get("annotation_id")
                                        for x in list_json("graded_auto_exposures_v2")))
    auto = _latest_auto_report(run_id, ref) if exposure_saved else None
    if auto:
        auto = dict(auto)
        auto["score_detail"] = _metric_details(ref, auto.get("auto_assessment", {}), auto.get("score", {}),
            identity={"case_id": run.get("scenario_id"), "baseline": run.get("method"), "run_id": run_id,
                      "snapshot_id": run.get("snapshot_id"), "snapshot_hash": run.get("source_snapshot_hash"),
                      "output": run.get("summary"), "output_hash": output_hash, "evaluation_id": auto.get("evaluation_id"),
                      "assessment_source": "auto", "rating_stage_identity": _auto_rating_stage_identity(auto),
                      "scope": snapshot.get("frozen_scope")},
            evidence={x["evidence_id"]: x["value"] for x in case["evidence"]})
    case["auto"] = auto
    latest_job = latest_auto_state(run_id, output_hash, ref.get("reference_hash"), ref) if exposure_saved else None
    job_newer = bool(latest_job and (not auto or latest_job.get("updated_at", latest_job.get("created_at", "")) >= auto.get("created_at", "")))
    # A newer terminal job is authoritative for UI execution state even when
    # an older compatible report remains selectable as history. Otherwise a
    # failed retry can leave Page 4 displaying the old report's "running" or
    # completed state after the latest job has terminated.
    case["auto_status"] = ("hidden_until_explicit_reveal" if human and not exposure_saved else
                           latest_job.get("status") if latest_job and job_newer else
                           case["auto"].get("execution_status", case["auto"].get("status", "unknown")) if case["auto"] else
                           "unavailable")
    case["auto_error_type"] = latest_job.get("error_type") if job_newer else None
    case["auto_diagnostic"] = latest_job.get("blocked_reason") if job_newer else None
    case["auto_retryable"] = bool(latest_job.get("retryable")) if job_newer else False
    case["auto_linked_evaluation_id"] = latest_job.get("linked_evaluation_id") if job_newer else None
    case["output_status"] = "completed"
    return case


def _snapshot_evidence(snapshot):
    evidence = {}
    for view in snapshot.get("queryable_views", []):
        if view.get("view_ref"):
            evidence[view["view_ref"]] = view
        for row in view.get("rows", []):
            for key in ("condition_id", "fact_id", "comparison_id"):
                if row.get(key): evidence[row[key]] = row
    for item in snapshot.get("data_quality", []):
        if item.get("condition_id"): evidence[item["condition_id"]] = item
    return evidence


def _bundle_evidence(snapshot, reference, run=None):
    evidence_snapshot = snapshot
    adoption = reference.get("provenance", {}).get("reference_adoption", {})
    adopted_view = adoption.get("validation_results", {}).get("evidence", {}).get("deterministically_recomputed_view")
    if not snapshot.get("queryable_views") and isinstance(adopted_view, dict):
        evidence_snapshot = deepcopy(snapshot)
        evidence_snapshot["queryable_views"] = [adopted_view]
    elif not snapshot.get("queryable_views") and run is not None:
        # Deferred snapshots still have a frozen processed source. Rebuild the
        # deterministic evidence used by Auto so offline bundles remain reviewable.
        evidence_snapshot = deepcopy(snapshot)
        tables = auto_reference_tables(run, snapshot)
        evidence_snapshot["queryable_views"] = tables
        quality_table = next((t for t in tables if t.get("group_by") == "quality_context"), None)
        evidence_snapshot["data_quality"] = quality_table.get("rows", []) if quality_table else []
    elif not snapshot.get("queryable_views") and adoption.get("status") == "RETROSPECTIVE_DEV_ONLY":
        evidence_snapshot = deepcopy(snapshot)
        evidence_snapshot["queryable_views"] = prepared_views(snapshot, frozen_source(snapshot))
    evidence = _snapshot_evidence(evidence_snapshot)
    evidence_variants = {}

    def add_run_evidence(evidence_id, value):
        if not isinstance(evidence_id, str) or not evidence_id or value is None:
            return
        if evidence_id not in evidence:
            evidence[evidence_id] = value
            return
        if digest(evidence[evidence_id]) != digest(value):
            evidence_variants.setdefault(evidence_id, []).append(value)

    if isinstance(run, dict):
        # B2's selected fact cards are actual generation inputs, and their IDs
        # are valid supporting_refs even though they are not snapshot view IDs.
        generation_input = run.get("generation_input") or {}
        for fact in generation_input.get("selected_facts", []):
            if isinstance(fact, dict):
                add_run_evidence(fact.get("fact_id"), fact)

        # B3 can cite a tool-produced ranked view which does not exist in the
        # frozen snapshot. Include the actual observation/result, never a
        # reconstructed equivalent.
        def collect(value):
            if isinstance(value, dict):
                if value.get("view_ref") and isinstance(value.get("rows"), list):
                    add_run_evidence(value.get("view_ref"), value)
                for child in value.values():
                    collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)
        collect(run.get("operation_history", []))
        collect(run.get("experiment_trace", {}).get("requests", []))
        if evidence_variants:
            for evidence_id, variants in evidence_variants.items():
                evidence[evidence_id] = {"value": evidence[evidence_id],
                    "additional_run_evidence_variants": variants,
                    "variant_note": "The same evidence ID appeared with different exact values in snapshot and run trace; all observed values are retained."}
    return [{"evidence_id": evidence_id, "value": value}
            for evidence_id, value in evidence.items()]


@evaluator.get("/graded/workspace/hrr/{run_id}/{annotator_id}")
def p04_workspace_get_hrr(run_id: str, annotator_id: str):
    return {"hrr": _hrr_for(run_id, annotator_id)}


@evaluator.post("/graded/workspace/assisted/reveal-auto")
def p04_workspace_assisted_reveal_auto(payload: dict):
    """Record explicit post-Auto assisted access without opening the blind-review gate."""
    validate_storage_access()
    run_id = payload.get("run_id")
    annotator_id = payload.get("annotator_id")
    reference_version = payload.get("reference_version")
    if not all(isinstance(value, str) and value.strip() for value in (run_id, annotator_id, reference_version)):
        raise HTTPException(422, detail={"code": "ASSISTED_REVIEW_IDENTITY_REQUIRED"})
    if payload.get("reviewer_confirmed_auto_view") is not True:
        raise HTTPException(422, detail={"code": "AUTO_VIEW_ATTESTATION_REQUIRED"})
    attestation_reason = payload.get("attestation_reason")
    if not isinstance(attestation_reason, str) or not attestation_reason.strip():
        raise HTTPException(422, detail={"code": "AUTO_VIEW_ATTESTATION_REASON_REQUIRED"})
    run, reference = _run_reference(run_id, reference_version=reference_version)
    if (not reference or reference.get("split") != "DEV" or reference.get("reference_status") != "FROZEN"
            or run.get("status") != "completed"):
        raise HTTPException(404, detail={"code": "ASSISTED_CASE_NOT_AVAILABLE"})
    auto = _latest_auto_report(run_id, reference)
    if not auto or auto.get("execution_status") not in ("completed", "partial"):
        raise HTTPException(409, detail={"code": "COMPATIBLE_SAVED_AUTO_REPORT_REQUIRED"})
    output_hash = digest(run.get("summary") or "")
    ident = "assistedexposure_" + digest({"run_id": run_id, "annotator_id": annotator_id,
        "reference_version": reference_version, "output_hash": output_hash,
        "auto_evaluation_id": auto.get("evaluation_id")})[:16]
    try:
        existing = get_json("p04_assisted_auto_exposures_v2", ident)
        return existing
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    record = {"exposure_id": ident, "run_id": run_id, "annotator_id": annotator_id,
        "snapshot_id": run.get("snapshot_id"), "snapshot_hash": run.get("source_snapshot_hash"),
        "output_hash": output_hash, "reference_version": reference_version,
        "reference_hash": reference.get("reference_hash"), "auto_evaluation_id": auto.get("evaluation_id"),
        "completion_mode": "assisted_after_auto", "reviewer_confirmed_auto_view": True,
        "attestation_reason": attestation_reason.strip(), "attested_at": datetime.now(timezone.utc).isoformat(),
        "historical_view_time": None, "provenance": {"source": "reviewer_attestation",
            "note": "Records the reviewer confirmation at assisted-workflow entry; no earlier timestamp is inferred."}}
    put_json("p04_assisted_auto_exposures_v2", ident, record)
    return record


@evaluator.get("/graded/workspace/assisted/cases/{run_id}")
def p04_workspace_assisted_case(run_id: str, annotator_id: str, reference_version: str):
    run, reference = _run_reference(run_id, reference_version=reference_version)
    if (not reference or reference.get("split") != "DEV" or reference.get("reference_status") != "FROZEN"
            or run.get("status") != "completed"):
        raise HTTPException(404, detail={"code": "ASSISTED_CASE_NOT_AVAILABLE"})
    output_hash = digest(run.get("summary") or "")
    auto = _latest_auto_report(run_id, reference)
    exposure = _assisted_auto_exposure(run_id, annotator_id, reference_version,
        reference.get("reference_hash"), output_hash, auto.get("evaluation_id") if auto else None)
    if not exposure or not auto:
        raise HTTPException(409, detail={"code": "ASSISTED_AUTO_EXPOSURE_REQUIRED"})
    case = p04_workspace_case(run_id, annotator_id, reference_version)
    case.update(reference=reference, evidence=_bundle_evidence(load_snapshot(run["snapshot_id"]), reference, run),
        auto=deepcopy(auto), auto_status="assisted_after_auto", completion_mode="assisted_after_auto",
        auto_exposure=exposure, summary_span_gaps=deepcopy(auto.get("summary_span_gaps", [])),
        hrr_status="complete" if case.get("hrr_saved") else "pending",
        hrr_record=_hrr_for(run_id, annotator_id))
    case["auto"]["score_detail"] = _metric_details(reference, auto.get("auto_assessment", {}), auto.get("score", {}),
        identity={"case_id": run.get("scenario_id"), "baseline": run.get("method"), "run_id": run_id,
            "snapshot_id": run.get("snapshot_id"), "snapshot_hash": run.get("source_snapshot_hash"),
            "output": run.get("summary"), "output_hash": output_hash, "evaluation_id": auto.get("evaluation_id"),
            "assessment_source": "auto", "rating_stage_identity": _auto_rating_stage_identity(auto),
            "scope": load_snapshot(run["snapshot_id"]).get("frozen_scope")},
        evidence={item["evidence_id"]: item["value"] for item in case["evidence"]})
    return case


@evaluator.get("/graded/workspace/drafts/{run_id}/{annotator_id}")
def p04_workspace_get_draft(run_id: str, annotator_id: str, reference_version: str | None = None):
    run, ref = _run_reference(run_id, reference_version=reference_version)
    if not ref:
        return {"draft": None}
    snapshot = load_snapshot(run["snapshot_id"])
    output_hash = digest(run.get("summary") or "")
    rows = [d for d in list_json("graded_drafts_v2") if d.get("run_id") == run_id
            and d.get("annotator_id") == annotator_id and d.get("reference_hash") == ref.get("reference_hash")
            and d.get("reference_version") == ref.get("reference_version")
            and d.get("output_hash") == output_hash
            and d.get("snapshot_hash") == snapshot.get("provenance", {}).get("snapshot_hash")]
    return {"draft": max(rows, key=lambda x: (str(x.get("updated_at") or x.get("created_at") or ""),
                                               int(x.get("revision", 0)))) if rows else None}


@evaluator.put("/graded/workspace/drafts")
def p04_workspace_save_draft(request: P04DraftRequest):
    validate_storage_access()
    run, ref = _run_reference(request.run_id, reference_version=request.reference_version)
    if not ref: raise HTTPException(404, detail={"code": "FROZEN_REFERENCE_NOT_FOUND"})
    snapshot = load_snapshot(run["snapshot_id"])
    identity = (request.snapshot_hash == snapshot.get("provenance", {}).get("snapshot_hash") and
                request.output_hash == digest(run.get("summary") or "") and
                request.reference_version == ref.get("reference_version") and request.reference_hash == ref.get("reference_hash"))
    if not identity: raise HTTPException(409, detail={"code": "DRAFT_CASE_IDENTITY_MISMATCH"})
    if request.completion_mode == "assisted_after_auto":
        exposure = _assisted_auto_exposure(request.run_id, request.annotator_id, request.reference_version,
                                           request.reference_hash, request.output_hash,
                                           request.source_auto_evaluation_id)
        provenance = request.annotation.get("annotation_provenance", {})
        if (not request.reviewer_confirmed_auto_view or not exposure or
                provenance.get("completion_mode") != "assisted_after_auto" or
                provenance.get("independent_before_auto") is not False or
                provenance.get("source_auto_evaluation_id") != exposure.get("auto_evaluation_id") or
                provenance.get("reviewer_id") != request.annotator_id):
            raise HTTPException(409, detail={"code": "ASSISTED_DRAFT_PROVENANCE_MISMATCH"})
        if request.annotation.get("annotation_status") != "incomplete":
            raise HTTPException(422, detail={"code": "ASSISTED_DRAFT_CANNOT_BE_MARKED_COMPLETE"})
    elif request.reviewer_confirmed_auto_view or request.source_auto_evaluation_id:
        raise HTTPException(422, detail={"code": "INDEPENDENT_DRAFT_CANNOT_CARRY_ASSISTED_EXPOSURE"})
    previous = [d for d in list_json("graded_drafts_v2") if d.get("run_id") == request.run_id
                and d.get("annotator_id") == request.annotator_id and d.get("reference_hash") == ref.get("reference_hash")
                and d.get("output_hash") == digest(run.get("summary") or "")
                and d.get("snapshot_hash") == snapshot.get("provenance", {}).get("snapshot_hash")]
    record = {"draft_id": new_id("gradedraft"), **request.model_dump(mode="json"),
              "revision": max((d.get("revision", 0) for d in previous), default=0) + 1,
              "created_at": datetime.now(timezone.utc).isoformat(), "updated_at": datetime.now(timezone.utc).isoformat()}
    put_json("graded_drafts_v2", record["draft_id"], record)
    return record


@evaluator.post("/graded/workspace/reveal-auto")
def p04_workspace_reveal_auto(payload: dict):
    validate_storage_access()
    run_id, annotator_id = payload.get("run_id"), payload.get("annotator_id")
    if not isinstance(run_id, str) or not isinstance(annotator_id, str):
        raise HTTPException(422, detail={"code": "RUN_AND_ANNOTATOR_REQUIRED"})
    run, ref = _run_reference(run_id)
    human = _latest_case_human(run, ref, annotator_id)
    if not human or not human.get("submitted_at") or human.get("annotation_status") != "complete" or human.get("annotation_mode") != "strict":
        raise HTTPException(409, detail={"code": "COMPLETE_STRICT_HUMAN_SUBMISSION_REQUIRED_BEFORE_AUTO"})
    if not ref or human.get("reference_hash") != ref.get("reference_hash") or human.get("output_hash") != digest(run.get("summary") or ""):
        raise HTTPException(409, detail={"code": "AUTO_HUMAN_IDENTITY_MISMATCH"})
    ident = "exposure_" + digest({"run_id": run_id, "annotator_id": annotator_id, "annotation_id": human["annotation_id"]})[:16]
    record = {"exposure_id": ident, "run_id": run_id, "annotator_id": annotator_id,
              "annotation_id": human["annotation_id"], "reference_hash": ref["reference_hash"],
              "output_hash": human["output_hash"], "exposed_at": datetime.now(timezone.utc).isoformat()}
    try:
        return get_json("graded_auto_exposures_v2", ident)
    except HTTPException as exc:
        if exc.status_code != 404: raise
    put_json("graded_auto_exposures_v2", ident, record)
    return record


@router.post("/analytics", response_model=AnalyticsResponse, response_model_exclude_unset=True)
def analytics(request: AnalyticsRequest):
    snapshot = create_snapshot(request)
    return {"snapshot_id": snapshot["identity"]["snapshot_id"], "analytical_snapshot": snapshot}


@router.get("/snapshots/{snapshot_id}", response_model=Snapshot, response_model_exclude_unset=True)
def snapshot(snapshot_id: str):
    return load_snapshot(snapshot_id)


@router.get("/scenarios", response_model=CatalogueResponse, response_model_exclude_unset=True)
def scenarios():
    return catalogue()


@router.post("/experiments/prepare", response_model=AnalyticsResponse, response_model_exclude_unset=True)
def prepare_experiment(request: PrepareExperimentRequest):
    spec = resolve(request.scenario_id, request.catalogue_hash)
    snapshot = create_snapshot(AnalyticsRequest(dataset_id=request.dataset_id, generation_scenario=spec), materialize=False,
                               catalogue_binding={"version": catalogue()["catalogue_version"], "hash": request.catalogue_hash,
                                                  "evaluation_mode": request.evaluation_mode})
    readiness = (_prepare_reference_readiness(snapshot) if request.evaluation_mode else
                 {"status": "not_requested", "reason": "Reference readiness is required only for evaluation-mode experiments."})
    return {"snapshot_id": snapshot["identity"]["snapshot_id"], "analytical_snapshot": snapshot,
            "reference_readiness": readiness}


@router.post("/summaries/generate", response_model=RunResponse, response_model_exclude_unset=True)
def summary(request: SummaryRequest, background_tasks: BackgroundTasks):
    """Backward-compatible sync generation endpoint."""
    snapshot_for_reference = load_snapshot(request.snapshot_id)
    if snapshot_for_reference.get("provenance", {}).get("catalogue", {}).get("evaluation_mode") is True:
        matching = [ref for ref in list_json("graded_references_v2")
                    if ref.get("snapshot_id") == request.snapshot_id
                    and ref.get("scenario_id") == snapshot_for_reference["identity"].get("scenario_id")
                    and ref.get("question_id") == snapshot_for_reference["identity"].get("question_id")
                    and ref.get("dataset_hash") == snapshot_for_reference["identity"].get("dataset_hash")
                    and ref.get("reference_status") == "FROZEN" and ref.get("split") == "DEV"]
        if not matching:
            raise HTTPException(409, detail={"code": "P04_REFERENCE_NOT_READY",
                                             "message": "Return to Experiment Setup and resolve the frozen-reference prerequisites before generating evaluation outputs."})
        try:
            candidate = matching[0]
            context = "DEV" if candidate.get("split") == "DEV" else "HELD-OUT"
            if candidate.get("provenance", {}).get("reference_adoption", {}).get("status") == "RETROSPECTIVE_DEV_ONLY":
                context = "DEV"
            validate_auto_reference(snapshot_for_reference, snapshot_for_reference["identity"],
                                    candidate.get("reference_version"), context)
        except Exception as exc:
            raise HTTPException(409, detail={"code": "P04_REFERENCE_NOT_READY", "message": str(exc)}) from exc
    refs = [r for r in list_json("evaluation_references_v2") if r["snapshot_id"] == request.snapshot_id]
    if refs:
        enforce_freeze(refs[0], request.config)
    p04_refs = [r for r in list_json("graded_references_v2") if r.get("snapshot_id") == request.snapshot_id]
    if any(r.get("provenance", {}).get("reference_adoption", {}).get("status") == "RETROSPECTIVE_DEV_ONLY"
           for r in p04_refs):
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_DEV_SNAPSHOT_GENERATION_CLOSED"})
    if p04_refs and p04_refs[-1].get("reference_status") == "PENDING":
        raise HTTPException(409, detail={"code": "P04_REFERENCE_NOT_FROZEN"})
    result = generate(load_snapshot(request.snapshot_id), request.method, request.config)
    if result.get("status") == "completed":
        enqueue_auto(result["run_id"], run_task=background_tasks)
    return result


def _summary_job_key(request: SummaryRequest) -> str:
    return digest({"snapshot_id": request.snapshot_id, "method": request.method,
                   "config": request.config.model_dump(), "method_manifest": method_manifest()})


def _summary_prerequisite_check(request: SummaryRequest) -> None:
    snapshot_for_reference = load_snapshot(request.snapshot_id)
    if snapshot_for_reference.get("provenance", {}).get("catalogue", {}).get("evaluation_mode") is True:
        matching = [ref for ref in list_json("graded_references_v2")
                    if ref.get("snapshot_id") == request.snapshot_id
                    and ref.get("scenario_id") == snapshot_for_reference["identity"].get("scenario_id")
                    and ref.get("question_id") == snapshot_for_reference["identity"].get("question_id")
                    and ref.get("dataset_hash") == snapshot_for_reference["identity"].get("dataset_hash")
                    and ref.get("reference_status") == "FROZEN" and ref.get("split") == "DEV"]
        if not matching:
            raise HTTPException(409, detail={"code": "P04_REFERENCE_NOT_READY",
                                             "message": "Return to Experiment Setup and resolve the frozen-reference prerequisites before generating evaluation outputs."})
        try:
            candidate = matching[0]
            context = "DEV" if candidate.get("split") == "DEV" else "HELD-OUT"
            if candidate.get("provenance", {}).get("reference_adoption", {}).get("status") == "RETROSPECTIVE_DEV_ONLY":
                context = "DEV"
            validate_auto_reference(snapshot_for_reference, snapshot_for_reference["identity"],
                                    candidate.get("reference_version"), context)
        except Exception as exc:
            raise HTTPException(409, detail={"code": "P04_REFERENCE_NOT_READY", "message": str(exc)}) from exc
    refs = [r for r in list_json("evaluation_references_v2") if r["snapshot_id"] == request.snapshot_id]
    if refs:
        enforce_freeze(refs[0], request.config)
    p04_refs = [r for r in list_json("graded_references_v2") if r.get("snapshot_id") == request.snapshot_id]
    if any(r.get("provenance", {}).get("reference_adoption", {}).get("status") == "RETROSPECTIVE_DEV_ONLY"
           for r in p04_refs):
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_DEV_SNAPSHOT_GENERATION_CLOSED"})
    if p04_refs and p04_refs[-1].get("reference_status") == "PENDING":
        raise HTTPException(409, detail={"code": "P04_REFERENCE_NOT_FROZEN"})


def _summary_job_error(exc: Exception, run_id: str | None = None) -> dict:
    if isinstance(exc, HTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        payload = {"code": detail.get("code", f"HTTP_{exc.status_code}"),
                   "message": detail.get("message", str(detail))}
        if run_id:
            payload["run_id"] = run_id
        return payload
    payload = {"code": type(exc).__name__, "message": str(exc)}
    if run_id:
        payload["run_id"] = run_id
    return payload


def _summary_job_is_stale(job: dict, *, now: datetime | None = None) -> bool:
    if job.get("status") != "running":
        return False
    stamp = job.get("updated_at") or job.get("started_at") or job.get("created_at")
    if not isinstance(stamp, str):
        return False
    try:
        last = datetime.fromisoformat(stamp)
    except ValueError:
        return False
    current = now or datetime.now(timezone.utc)
    return (current - last).total_seconds() > _SUMMARY_STALE_SECONDS


def _fail_stale_summary_job(job_id: str) -> dict:
    """Mark orphaned running jobs as failed after the stale timeout."""
    with _SUMMARY_JOB_LOCK:
        job = get_json("summary_generation_jobs_v2", job_id)
        if not _summary_job_is_stale(job):
            return job
        job.update(status="failed", updated_at=datetime.now(timezone.utc).isoformat(),
                   error={"code": "SUMMARY_JOB_STALE_TIMEOUT",
                          "message": "Job stayed in running state for over 20 minutes and was marked failed."})
        put_json("summary_generation_jobs_v2", job_id, job)
    return job


def _execute_summary_job(job_id: str) -> dict:
    with _SUMMARY_JOB_LOCK:
        job = get_json("summary_generation_jobs_v2", job_id)
        if job.get("status") in ("completed", "failed"):
            return job
        if job.get("status") == "running":
            return job
        job.update(status="running", started_at=datetime.now(timezone.utc).isoformat(),
                   updated_at=datetime.now(timezone.utc).isoformat(), error=None)
        put_json("summary_generation_jobs_v2", job_id, job)

    request = SummaryRequest(snapshot_id=job["snapshot_id"], method=job["method"], config=job["config"])
    try:
        result = generate(load_snapshot(request.snapshot_id), request.method, request.config)
        if result.get("status") == "completed":
            # Enqueue only: Auto runs on a daemon thread so summary job completion
            # stays fast and tunnel polls are not held for the full Auto LLM pass.
            enqueue_auto(result["run_id"])
        job.update(status="completed" if result.get("status") == "completed" else "failed",
                   run_id=result.get("run_id"), run_status=result.get("status"),
                   updated_at=datetime.now(timezone.utc).isoformat())
        if result.get("status") != "completed":
            job["error"] = {"code": result.get("error_code") or "GENERATION_FAILED",
                            "message": "Baseline generation did not complete.", "run_id": result.get("run_id")}
    except Exception as exc:
        job.update(status="failed", updated_at=datetime.now(timezone.utc).isoformat(),
                   error=_summary_job_error(exc))
    put_json("summary_generation_jobs_v2", job_id, job)
    return job


def _ensure_auto_for_completed_run(run_id: str) -> None:
    """Ensure Auto evaluation is dispatched for a completed saved run."""
    try:
        run = get_json("runs_v2", run_id)
    except HTTPException:
        return
    if run.get("status") != "completed":
        return
    try:
        # Never run Auto inline here: this helper is called from summary job GET/POST
        # reuse paths and must return quickly under the Cloudflare tunnel budget.
        enqueue_auto(run_id)
    except Exception:
        # Never fail summary generation flow because of Auto background follow-up.
        pass


@router.post("/summaries/generate-async")
def summary_async(request: SummaryRequest, background_tasks: BackgroundTasks):
    _summary_prerequisite_check(request)
    job_key = _summary_job_key(request)
    with _SUMMARY_JOB_LOCK:
        existing = next((item for item in list_json("summary_generation_jobs_v2")
                         if item.get("job_key") == job_key and item.get("status") in ("queued", "running", "completed")), None)
        if existing:
            if existing.get("status") == "running" and _summary_job_is_stale(existing):
                return _fail_stale_summary_job(existing["job_id"])
            if existing.get("status") == "completed" and isinstance(existing.get("run_id"), str):
                _ensure_auto_for_completed_run(existing["run_id"])
            return existing
        record = {
            "job_id": new_id("sumjob"),
            "job_key": job_key,
            "snapshot_id": request.snapshot_id,
            "method": request.method,
            "config": request.config.model_dump(),
            "status": "queued",
            "run_id": None,
            "run_status": None,
            "error": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        put_json("summary_generation_jobs_v2", record["job_id"], record)
    background_tasks.add_task(_execute_summary_job, record["job_id"])
    return record


@router.get("/summaries/jobs/{job_id}")
def summary_job(job_id: str):
    job = get_json("summary_generation_jobs_v2", job_id)
    if _summary_job_is_stale(job):
        job = _fail_stale_summary_job(job_id)
    if job.get("status") == "completed" and isinstance(job.get("run_id"), str):
        _ensure_auto_for_completed_run(job["run_id"])
    return job


@router.get("/summaries/runs/{run_id}", response_model=RunResponse, response_model_exclude_unset=True)
def run(run_id: str):
    return get_json("runs_v2", run_id)


def reference_for(snapshot_id):
    return get_json("evaluation_references_v2", snapshot_id)


def protocol_for(version):
    return next((p for p in list_json("protocols_v2") if p["version"] == version), None)


def enforce_freeze(ref, config):
    protocol = protocol_for(ref["protocol_version"])
    if ref["split"] == "HELD-OUT" and (ref["freeze_status"] != "FROZEN" or not protocol or protocol["freeze_status"] != "FROZEN"):
        raise HTTPException(409, detail={"code": "HELD_OUT_REQUIRES_PROTOCOL_FREEZE"})
    if ref["freeze_status"] == "FROZEN":
        if ref["generation_config"] != config.model_dump() or ref["method_manifest"] != method_manifest():
            raise HTTPException(409, detail={"code": "FROZEN_GENERATION_CONFIG_CHANGED"})
    return protocol


@router.post("/benchmarks/run")
def benchmark(request: BenchmarkRequest):
    snapshot = load_snapshot(request.snapshot_id)
    frozen_source(snapshot)
    # Freeze the evaluator reference/configuration independently before a benchmark.
    ref = reference_for(request.snapshot_id)
    protocol = enforce_freeze(ref, request.config)
    bench_id = new_id("bench")
    record = {"benchmark_run_id": bench_id, "snapshot_id": request.snapshot_id,
              "scenario_id": ref["scenario_id"], "question_id": snapshot["identity"]["question_id"],
              "split": ref["split"], "reference_hash": ref["reference_hash"],
              "method_manifest": method_manifest(),
              "protocol": protocol, "config": request.config.model_dump(), "runs": [], "status": "running",
              "final_score_eligible": False, "created_at": datetime.now(timezone.utc).isoformat()}
    put_json("benchmarks_v2", bench_id, record)
    for method in ("B1", "B2", "B3"):
        try:
            result = generate(snapshot, method, request.config, benchmark_run_id=bench_id)
            record["runs"].append({"run_id": result["run_id"], "method": method, "status": result["status"],
                                   "is_mock": result["is_mock"], "provider": result["provider"], "model": result["model"]})
        except HTTPException as exc:
            record["runs"].append({"method": method, "status": "failed", "error": exc.detail})
        put_json("benchmarks_v2", bench_id, record)
    record["status"] = "completed" if all(r["status"] == "completed" for r in record["runs"]) else "partial"
    real_complete = all(r["status"] == "completed" and not r.get("is_mock", True) for r in record["runs"])
    model_configs = {(r.get("provider"), r.get("model")) for r in record["runs"]}
    for r in record["runs"]:
        if "run_id" in r:
            run_record = get_json("runs_v2", r["run_id"])
            for step in run_record.get("operation_history", []):
                meta = step.get("planner", {})
                if "model" in meta:
                    model_configs.add((meta["provider"], meta["model"]))
    record["model_consistent"] = len(model_configs) == 1
    record["final_score_eligible"] = bool(real_complete and record["model_consistent"] and ref["final_score_inclusion"] and protocol and protocol["freeze_status"] == "FROZEN" and record["method_manifest"] == method_manifest())
    put_json("benchmarks_v2", bench_id, record)
    return record


@router.get("/benchmarks/{benchmark_run_id}")
def get_benchmark(benchmark_run_id: str):
    return get_json("benchmarks_v2", benchmark_run_id)


@evaluator.post("/protocols")
def save_protocol(request: Protocol):
    if protocol_for(request.version):
        raise HTTPException(409, detail={"code": "PROTOCOL_VERSION_EXISTS", "message": "Use a new version; existing protocol definitions are immutable."})
    ident = new_id("protocol")
    record = {"protocol_id": ident, **request.model_dump(mode="json")}
    record["protocol_hash"] = digest(record)
    put_json("protocols_v2", ident, record)
    return record


@evaluator.get("/protocols/{protocol_id}")
def get_protocol(protocol_id: str):
    return get_json("protocols_v2", protocol_id)


@evaluator.put("/references/{snapshot_id}")
def save_reference(snapshot_id: str, request: EvaluationReference):
    snapshot = load_snapshot(snapshot_id)
    if request.snapshot_id != snapshot_id or request.scenario_id != snapshot["identity"]["scenario_id"]:
        raise HTTPException(422, detail={"code": "REFERENCE_ID_MISMATCH"})
    # Any observed output locks the reference, even outside the benchmark route.
    if any(r["snapshot_id"] == snapshot_id for r in list_json("runs_v2")):
        raise HTTPException(409, detail={"code": "REFERENCE_LOCKED_AFTER_GENERATION"})
    existing = [r for r in list_json("evaluation_references_v2") if r["scenario_id"] == request.scenario_id]
    if any(r["split"] != request.split for r in existing):
        raise HTTPException(409, detail={"code": "SCENARIO_SPLIT_CONFLICT"})
    if any(r["snapshot_id"] == snapshot_id and r["freeze_status"] == "FROZEN" for r in existing):
        raise HTTPException(409, detail={"code": "REFERENCE_ALREADY_FROZEN"})
    # No expected facts are synthesized from generation candidates. Human/independent
    # evaluator authoring supplies the gold and explicit weights.
    record = request.model_dump(mode="json")
    record["method_manifest"] = method_manifest()
    record["reference_hash"] = digest(record)
    put_json("evaluation_references_v2", snapshot_id, record)
    return record


@evaluator.get("/references/{snapshot_id}")
def get_reference(snapshot_id: str):
    return reference_for(snapshot_id)


@evaluator.post("/annotations")
def annotate(request: Annotation):
    run = get_json("runs_v2", request.run_id)
    if run["status"] == "failed":
        raise HTTPException(422, detail={"code": "FAILED_RUN_NOT_ANNOTATABLE"})
    ref = reference_for(run["snapshot_id"])
    fact_ids = {f["fact_id"] for f in ref["expected_facts"]}
    qual_ids = {q["qualification_id"] for q in ref["required_qualifications"]}
    if set(request.expected_fact_coverage) != fact_ids or set(request.required_qualification_coverage) != qual_ids:
        raise HTTPException(422, detail={"code": "INCOMPLETE_COVERAGE_ANNOTATION"})
    ids = [c.claim_id for c in request.claims]
    if len(ids) != len(set(ids)):
        raise HTTPException(422, detail={"code": "DUPLICATE_CLAIM_ID"})
    if any(c.label == "Not evaluable" and c.numerical_correct is not None for c in request.claims):
        raise HTTPException(422, detail={"code": "NUMERICAL_LABEL_ON_NON_EVALUABLE_CLAIM"})
    ident = new_id("annotation")
    record = {"annotation_id": ident, **request.model_dump(mode="json"),
              "reference_hash": ref["reference_hash"], "created_at": datetime.now(timezone.utc).isoformat()}
    record["metrics"] = compute(record, ref)
    put_json("annotations_v2", ident, record)
    return record


@evaluator.put("/graded/references/{snapshot_id}")
def save_p04_reference(snapshot_id: str, request: P04Reference):
    validate_storage_access()
    snapshot = load_snapshot(snapshot_id)
    identity = snapshot["identity"]
    if (request.snapshot_id != snapshot_id or request.scenario_id != identity["scenario_id"] or
            request.question_id != identity["question_id"] or request.dataset_hash != identity["dataset_hash"]):
        raise HTTPException(422, detail={"code": "P04_REFERENCE_IDENTITY_MISMATCH"})
    # A saved run locks its source snapshot, not the immutable rubric history.
    # New rubric versions may be appended for retrospective evaluation of the
    # exact saved outputs; existing reports remain bound to their old version.
    if any(r.get("scenario_id") == request.scenario_id and r.get("split") != request.split
           for r in list_json("graded_references_v2")):
        raise HTTPException(409, detail={"code": "SCENARIO_SPLIT_CONFLICT"})
    ident = "gradedref_" + digest({"snapshot_id": snapshot_id, "reference_version": request.reference_version})[:16]
    record = request.model_dump(mode="json")
    record["reference_hash"] = digest(record)
    record["storage_id"] = ident
    record["created_at"] = datetime.now(timezone.utc).isoformat()
    try:
        existing = get_json("graded_references_v2", ident)
        old_content, new_content = dict(existing), dict(record)
        for item in (old_content, new_content):
            item.pop("created_at", None)
            item.pop("reference_hash", None)
            item.pop("storage_id", None)
        can_freeze = (existing.get("reference_status") == "PENDING" and record.get("reference_status") == "FROZEN" and
                      {**old_content, "reference_status": "FROZEN"} == new_content)
        if not can_freeze and existing.get("reference_hash") != record["reference_hash"]:
            raise HTTPException(409, detail={"code": "REFERENCE_VERSION_IMMUTABLE", "message": "Create a new reference version and snapshot."})
        if existing.get("reference_status") == "FROZEN" and record.get("reference_status") != "FROZEN":
            raise HTTPException(409, detail={"code": "FROZEN_REFERENCE_IMMUTABLE"})
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    put_json("graded_references_v2", ident, record)
    return record


def _adoption_scenario(snapshot: dict):
    scenario = deepcopy(snapshot.get("generation_scenario", {}))
    scenario.pop("snapshot_id", None)
    scenario.pop("analytical_source_refs", None)
    return scenario


def _prepare_reference_readiness(target_snapshot: dict) -> dict:
    """Bind an approved DEV rubric before generation only after deterministic equivalence checks."""
    identity = target_snapshot["identity"]
    candidates = [ref for ref in list_json("graded_references_v2")
                  if ref.get("scenario_id") == identity.get("scenario_id")
                  and ref.get("protocol_version") == "P04-graded-v2"
                  and ref.get("reference_status") == "FROZEN" and ref.get("split") == "DEV"
                  and not ref.get("provenance", {}).get("reference_adoption")]
    if not candidates:
        return {"status": "blocked", "reason": f"No approved frozen DEV P04 reference is available for scenario {identity.get('scenario_id')}.",
                "differences": {"approved_frozen_dev_reference": "missing"}}

    validations = []
    for source_ref in candidates:
        checks: dict[str, bool] = {}
        differences: dict[str, Any] = {}

        def compare(name, target, source):
            checks[name] = target == source
            if target != source:
                differences[name] = {"target": target, "source": source}

        source_snapshot = load_snapshot(source_ref["snapshot_id"])
        source_identity = source_snapshot["identity"]
        ref_payload = {key: value for key, value in source_ref.items()
                       if key not in ("reference_hash", "storage_id", "created_at")}
        compare("source_reference_hash", digest(ref_payload), source_ref.get("reference_hash"))
        compare("snapshot_identity_except_ids",
                {k: v for k, v in identity.items() if k not in ("snapshot_id", "dataset_id")},
                {k: v for k, v in source_identity.items() if k not in ("snapshot_id", "dataset_id")})
        compare("reference_identity", (source_ref.get("snapshot_id"), source_ref.get("scenario_id"),
                source_ref.get("question_id"), source_ref.get("dataset_hash")),
                (source_identity.get("snapshot_id"), source_identity.get("scenario_id"),
                 source_identity.get("question_id"), source_identity.get("dataset_hash")))
        compare("question_and_scenario_contract", _adoption_scenario(target_snapshot), _adoption_scenario(source_snapshot))
        compare("scope", target_snapshot.get("frozen_scope"), source_snapshot.get("frozen_scope"))
        compare("kpi_preparation", target_snapshot.get("analytical_primitives", {}).get("preparation"),
                source_snapshot.get("analytical_primitives", {}).get("preparation"))
        compare("preprocessing_version", identity.get("preprocessing_version"), source_identity.get("preprocessing_version"))
        target_meta = get_json("dataset_meta", identity["dataset_id"])
        source_meta = get_json("dataset_meta", source_identity["dataset_id"])
        compare("preprocessing_metadata", target_meta.get("preprocessing"), source_meta.get("preprocessing"))
        compare("dataset_validation_metadata", target_meta.get("validation"), source_meta.get("validation"))
        target_bytes_hash, source_bytes_hash = source_digest(identity["dataset_id"]), source_digest(source_identity["dataset_id"])
        compare("source_dataset_bytes_sha256", target_bytes_hash, source_bytes_hash)
        compare("dataset_hashes_match_metadata", (target_meta.get("sha256"), source_meta.get("sha256")),
                (identity.get("dataset_hash"), source_identity.get("dataset_hash")))
        compare("processed_source_hashes", (target_snapshot.get("provenance", {}).get("processed_source_hash"),
                source_snapshot.get("provenance", {}).get("processed_source_hash")), (target_bytes_hash, source_bytes_hash))
        target_frame = frozen_source(target_snapshot)
        source_frame = target_frame if target_bytes_hash == source_bytes_hash else frozen_source(source_snapshot)
        target_views = prepared_views(target_snapshot, target_frame)
        source_views = prepared_views(source_snapshot, source_frame)
        compare("recomputed_evidence_values", target_views, source_views)
        anchor_ids = {ref_id for fact in source_ref.get("expected_facts", []) for ref_id in fact.get("evidence_refs", [])}
        anchor_ids.update(ref_id for item in source_ref.get("required_qualifications", []) for ref_id in item.get("evidence_refs", []))
        source_views_by_id = {view.get("view_ref"): view for view in source_views}
        gold_view_id = source_ref.get("provenance", {}).get("gold_view_ref")
        gold_view = source_views_by_id.get(gold_view_id)
        if "evidence_anchor_manifest" in source_ref.get("provenance", {}):
            from .reference_evidence import verify_anchor_manifest
            anchors_valid, anchor_issues = verify_anchor_manifest(
                source_ref, source_snapshot, source_frame, source_views,
                target_snapshot, target_frame, target_views)
            compare("rubric_evidence_anchors", anchors_valid, True)
            if anchor_issues:
                differences["evidence_anchor_issues"] = anchor_issues
        else:
            compare("rubric_evidence_anchors", bool(anchor_ids) and anchor_ids == {gold_view_id}
                    and bool(gold_view) and gold_view.get("provenance", {}).get("result_hash")
                    == source_ref.get("provenance", {}).get("gold_result_hash"), True)
        try:
            from .graded_evaluation import _validate_reference
            _validate_reference(source_ref)
            rubric_valid = True
        except Exception:
            rubric_valid = False
        checks["approved_frozen_dev_rubric_valid"] = rubric_valid
        if not rubric_valid:
            differences["approved_frozen_dev_rubric_valid"] = "frozen reference failed P04 rubric validation"
        validation = {"checks": checks, "differences": differences,
                      "evidence": {"dataset_sha256": target_bytes_hash,
                                   "view_refs": [view.get("view_ref") for view in target_views],
                                   "result_hashes": [view.get("provenance", {}).get("result_hash") for view in target_views]}}
        validations.append((source_ref, validation))

    matching = [(ref, validation) for ref, validation in validations if all(validation["checks"].values())]
    if not matching:
        _, best = max(validations, key=lambda pair: sum(pair[1]["checks"].values()))
        return {"status": "blocked", "reason": "The available approved reference differs from this experiment; resolve the listed prerequisites before generating evaluation outputs.",
                "differences": best["differences"], "validation": best["checks"]}
    if len(matching) > 1:
        matching.sort(key=lambda pair: (pair[0].get("created_at", ""), pair[0].get("reference_version", "")))
    source_ref, validation = matching[0]
    bound_at = datetime.now(timezone.utc).isoformat()
    source_payload = {key: value for key, value in source_ref.items()
                      if key not in ("reference_hash", "storage_id", "created_at")}
    provenance = deepcopy(source_ref.get("provenance", {}))
    provenance["reference_binding"] = {
        "status": "APPROVED_EQUIVALENT_PRE_GENERATION", "path": "validated-equivalent-dev-binding-v1",
        "bound_at": bound_at,
        "source_reference": {"snapshot_id": source_ref["snapshot_id"], "reference_version": source_ref["reference_version"],
                             "reference_hash": source_ref["reference_hash"], "storage_id": source_ref.get("storage_id")},
        "validation_results": validation,
    }
    version = f"{source_ref['reference_version']}-bound-{identity['snapshot_id'][-8:]}"
    request = P04Reference.model_validate({**source_payload, "reference_version": version,
        "snapshot_id": identity["snapshot_id"], "dataset_hash": identity["dataset_hash"],
        "scenario_id": identity["scenario_id"], "question_id": identity["question_id"],
        "reference_status": "FROZEN", "split": "DEV", "provenance": provenance})
    bound = save_p04_reference(identity["snapshot_id"], request)
    return {"status": "ready", "reason": "A matching frozen DEV reference was validated and bound before generation.",
            "reference_version": bound["reference_version"], "reference_hash": bound["reference_hash"],
            "source_reference": provenance["reference_binding"]["source_reference"], "validation": validation}


def _retrospective_dev_equivalence(target_snapshot: dict, source_snapshot: dict, source_ref: dict):
    target_identity, source_identity = target_snapshot["identity"], source_snapshot["identity"]
    checks = {}
    differences = {}

    def compare(name, left, right):
        checks[name] = left == right
        if left != right:
            differences[name] = {"target": left, "source": right}

    compare("snapshot_identity_except_ids", {k: v for k, v in target_identity.items() if k not in ("snapshot_id", "dataset_id")},
            {k: v for k, v in source_identity.items() if k not in ("snapshot_id", "dataset_id")})
    compare("source_reference_identity",
            (source_ref.get("snapshot_id"), source_ref.get("scenario_id"), source_ref.get("question_id"), source_ref.get("dataset_hash")),
            (source_identity.get("snapshot_id"), source_identity.get("scenario_id"), source_identity.get("question_id"), source_identity.get("dataset_hash")))
    compare("generation_question_and_contract", _adoption_scenario(target_snapshot), _adoption_scenario(source_snapshot))
    compare("frozen_scope", target_snapshot.get("frozen_scope"), source_snapshot.get("frozen_scope"))
    compare("preparation", target_snapshot.get("analytical_primitives", {}).get("preparation"),
            source_snapshot.get("analytical_primitives", {}).get("preparation"))
    compare("preprocessing_version", target_identity.get("preprocessing_version"), source_identity.get("preprocessing_version"))

    target_meta = get_json("dataset_meta", target_identity["dataset_id"])
    source_meta = get_json("dataset_meta", source_identity["dataset_id"])
    compare("preprocessing_metadata", target_meta.get("preprocessing"), source_meta.get("preprocessing"))
    compare("dataset_validation_metadata", target_meta.get("validation"), source_meta.get("validation"))
    target_bytes_hash = source_digest(target_identity["dataset_id"])
    source_bytes_hash = source_digest(source_identity["dataset_id"])
    compare("dataset_bytes_sha256", target_bytes_hash, source_bytes_hash)
    compare("dataset_metadata_hash_matches_identity",
            (target_meta.get("sha256") == target_identity.get("dataset_hash"),
             source_meta.get("sha256") == source_identity.get("dataset_hash")), (True, True))
    compare("dataset_bytes_match_processed_source_hashes",
            (target_bytes_hash == target_snapshot.get("provenance", {}).get("processed_source_hash"),
             source_bytes_hash == source_snapshot.get("provenance", {}).get("processed_source_hash")), (True, True))

    target_df, source_df = frozen_source(target_snapshot), frozen_source(source_snapshot)
    target_views, source_views = prepared_views(target_snapshot, target_df), prepared_views(source_snapshot, source_df)
    target_view = target_views[0] if len(target_views) == 1 else None
    source_view = source_views[0] if len(source_views) == 1 else None
    compare("single_prepared_evidence_view", len(target_views), 1)
    compare("source_snapshot_materialized_view_matches_recomputation",
            source_snapshot.get("queryable_views"), source_views)
    compare("target_and_source_recomputed_evidence_views", target_view, source_view)

    kpi_metadata = next((item for item in compute_kpis(target_df) if item.get("id") == "KPI01"), None)
    actual_kpi_contract = ({**kpi_metadata, "formula": "SUM(quantity × unit_price)",
                            "eligible_rows": ["invoice_no does not start with C", "quantity > 0", "unit_price > 0", "inside frozen scope"]}
                           if kpi_metadata else None)
    expected_kpi_contract = {"id": "KPI01", "name": "Gross Positive Sales Value",
                             "value": kpi_metadata.get("value") if kpi_metadata else None,
                             "unit": "GBP", "formula_id": "F01", "formula": "SUM(quantity × unit_price)",
                             "eligible_rows": ["invoice_no does not start with C", "quantity > 0", "unit_price > 0", "inside frozen scope"]}
    compare("kpi01_contract", actual_kpi_contract, expected_kpi_contract)
    facts = source_ref.get("expected_facts", [])
    facts_by_id = {fact.get("fact_id"): fact for fact in facts}
    evidence_view_ref = source_view.get("view_ref") if source_view else None
    evidence_refs = {ref_id for fact in facts for ref_id in fact.get("evidence_refs", [])}
    evidence_refs.update(ref_id for item in source_ref.get("required_qualifications", []) for ref_id in item.get("evidence_refs", []))
    compare("rubric_evidence_anchors", bool(evidence_view_ref and evidence_refs == {evidence_view_ref}
            and source_ref.get("provenance", {}).get("gold_view_ref") == evidence_view_ref
            and source_ref.get("provenance", {}).get("gold_result_hash") == (source_view or {}).get("provenance", {}).get("result_hash")), True)

    top_rows = sorted((target_view or {}).get("rows", []), key=lambda row: (-row.get("KPI01", 0), row.get("group", "")))[:3]
    all_ranked_rows = sorted((target_view or {}).get("rows", []), key=lambda row: (-row.get("KPI01", 0), row.get("group", "")))
    compare("strict_top_three_boundary", len(all_ranked_rows) > 3 and all_ranked_rows[2].get("KPI01") > all_ranked_rows[3].get("KPI01"), True)
    fact_anchor_checks = []
    if len(top_rows) == 3 and len(facts) == 6:
        for rank, row in enumerate(top_rows, 1):
            country = row.get("group")
            amount = format(Decimal(str(row.get("KPI01"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ",")
            rank_fact = facts_by_id.get(f"S04-PROPOSED-EF{rank * 2 - 1:02d}", {})
            amount_fact = facts_by_id.get(f"S04-PROPOSED-EF{rank * 2:02d}", {})
            rank_anchors = rank_fact.get("anchors", {})
            amount_anchors = amount_fact.get("anchors", {})
            fact_anchor_checks.extend([
                country in rank_anchors.get("0", "") and country in rank_anchors.get("3", "")
                and f"#{rank}" in rank_fact.get("statement", ""),
                country in amount_anchors.get("0", "") and country in amount_anchors.get("3", "")
                and amount in amount_anchors.get("0", "") and amount in amount_anchors.get("3", "")
                and "GBP" in amount_anchors.get("0", "") and "GBP" in amount_anchors.get("3", ""),
            ])
    compare("frozen_rubric_facts_match_ranked_evidence", fact_anchor_checks, [True] * 6)
    checks["reference_rubric_valid"] = source_ref.get("reference_status") == "FROZEN" and source_ref.get("split") == "DEV" and source_ref.get("protocol_version") == "P04-graded-v2"
    if not checks["reference_rubric_valid"]:
        differences["reference_rubric_valid"] = {"reference_status": source_ref.get("reference_status"), "split": source_ref.get("split"), "protocol_version": source_ref.get("protocol_version")}

    return {"checks": checks, "differences": differences,
            "evidence": {"dataset_sha256": target_bytes_hash,
                         "processed_source_hash": target_snapshot.get("provenance", {}).get("processed_source_hash"),
                         "view_ref": evidence_view_ref,
                         "view_result_hash": (target_view or {}).get("provenance", {}).get("result_hash"),
                         "view_row_count": len((target_view or {}).get("rows", [])),
                         "deterministically_recomputed_view": target_view,
                         "top_three": [{"country": row.get("group"), "KPI01": row.get("KPI01"), "unit": "GBP"} for row in top_rows]},
            "source_rubric_hash": digest(source_ref.get("expected_facts", []))}


@evaluator.post("/graded/references/{snapshot_id}/adopt-retrospective-dev")
def adopt_retrospective_dev_reference(snapshot_id: str, request: P04RetrospectiveDevAdoptionRequest):
    validate_storage_access()
    target_snapshot = load_snapshot(snapshot_id)
    source_snapshot = load_snapshot(request.source_snapshot_id)
    source_ref = next((ref for ref in list_json("graded_references_v2")
                       if ref.get("snapshot_id") == request.source_snapshot_id
                       and ref.get("reference_version") == request.source_reference_version
                       and ref.get("reference_hash") == request.source_reference_hash), None)
    if source_ref is None:
        raise HTTPException(404, detail={"code": "RETROSPECTIVE_SOURCE_REFERENCE_NOT_FOUND"})
    if source_ref.get("reference_status") != "FROZEN" or source_ref.get("split") != "DEV":
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_SOURCE_MUST_BE_FROZEN_DEV"})
    if any(ref.get("snapshot_id") == snapshot_id for ref in list_json("graded_references_v2")):
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_TARGET_ALREADY_HAS_REFERENCE"})
    runs = [run for run in list_json("runs_v2") if run.get("snapshot_id") == snapshot_id]
    completed_methods = {run.get("method") for run in runs if run.get("status") == "completed"
                         and run.get("scenario_id") == target_snapshot["identity"].get("scenario_id")
                         and run.get("question_id") == target_snapshot["identity"].get("question_id")
                         and run.get("source_snapshot_hash") == target_snapshot.get("provenance", {}).get("snapshot_hash")}
    if not {"B1", "B2", "B3"} <= completed_methods:
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_DEV_RUN_SET_INCOMPLETE",
                                         "completed_methods": sorted(completed_methods), "required_methods": ["B1", "B2", "B3"]})

    source_ref_copy = {key: value for key, value in source_ref.items()
                       if key not in ("reference_hash", "storage_id", "created_at")}
    if digest(source_ref_copy) != source_ref.get("reference_hash"):
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_SOURCE_REFERENCE_HASH_INVALID"})
    validation = _retrospective_dev_equivalence(target_snapshot, source_snapshot, source_ref)
    if not all(validation["checks"].values()):
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_DEV_EQUIVALENCE_FAILED",
                                         "validation": validation["checks"], "differences": validation["differences"]})

    adopted_at = datetime.now(timezone.utc).isoformat()
    reference_version = f"{source_ref['reference_version']}-retrospective-dev-{snapshot_id[-8:]}"
    provenance = deepcopy(source_ref.get("provenance", {}))
    provenance["reference_adoption"] = {
        "status": "RETROSPECTIVE_DEV_ONLY", "path": "validated-retrospective-dev-v1",
        "adopted_at": adopted_at, "created_at": adopted_at,
        "adoption_reason": request.adoption_reason,
        "source_reference": {"snapshot_id": source_ref["snapshot_id"], "reference_version": source_ref["reference_version"],
                             "reference_hash": source_ref["reference_hash"], "storage_id": source_ref.get("storage_id")},
        "source_snapshot_hash": source_snapshot.get("provenance", {}).get("snapshot_hash"),
        "target_snapshot_hash": target_snapshot.get("provenance", {}).get("snapshot_hash"),
        "validated_run_ids": sorted(run["run_id"] for run in runs if run.get("status") == "completed"
                                     and run.get("method") in ("B1", "B2", "B3")
                                     and run.get("scenario_id") == target_snapshot["identity"].get("scenario_id")
                                     and run.get("question_id") == target_snapshot["identity"].get("question_id")
                                     and run.get("source_snapshot_hash") == target_snapshot.get("provenance", {}).get("snapshot_hash")),
        "validation_results": validation,
    }
    adopted = P04Reference.model_validate({**source_ref_copy,
        "reference_version": reference_version, "snapshot_id": snapshot_id,
        "scenario_id": target_snapshot["identity"]["scenario_id"],
        "question_id": target_snapshot["identity"]["question_id"],
        "dataset_hash": target_snapshot["identity"]["dataset_hash"],
        "reference_status": "FROZEN", "split": "DEV", "provenance": provenance}).model_dump(mode="json")
    ident = "gradedref_" + digest({"snapshot_id": snapshot_id, "reference_version": reference_version})[:16]
    record = {**adopted, "reference_hash": digest(adopted), "storage_id": ident, "created_at": adopted_at}
    try:
        get_json("graded_references_v2", ident)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    else:
        raise HTTPException(409, detail={"code": "RETROSPECTIVE_REFERENCE_ID_IMMUTABLE"})
    put_json("graded_references_v2", ident, record)
    return record


@evaluator.get("/graded/references/{snapshot_id}")
def get_p04_reference(snapshot_id: str, reference_version: str | None = None):
    matches = [r for r in list_json("graded_references_v2") if r.get("snapshot_id") == snapshot_id and
               (reference_version is None or r.get("reference_version") == reference_version)]
    if not matches:
        raise HTTPException(404, detail="P04 reference not found")
    matches.sort(key=lambda r: (r.get("reference_status") == "FROZEN", r.get("created_at", "")), reverse=True)
    return matches[0]


@evaluator.post("/graded/hrr")
def save_p04_hrr(request: P04HRR):
    """Save independent reader reliability before reference-based grading."""
    validate_storage_access()
    run = get_json("runs_v2", request.run_id)
    if run.get("status") == "failed":
        raise HTTPException(422, detail={"code": "FAILED_RUN_HAS_NO_HRR_OUTPUT"})
    if request.source_output_hash != digest(run.get("summary") or ""):
        raise HTTPException(409, detail={"code": "HRR_OUTPUT_HASH_MISMATCH"})
    if any(a.get("run_id") == request.run_id and a.get("annotator_id") == request.annotator_id
           for a in list_json("graded_annotations_v2")):
        raise HTTPException(409, detail={"code": "HRR_MUST_PRECEDE_REFERENCE_ANNOTATION"})
    ident = "hrr_" + digest({"run_id": request.run_id, "annotator_id": request.annotator_id})[:16]
    record = {"hrr_id": ident, **request.model_dump(mode="json"),
              "created_at": datetime.now(timezone.utc).isoformat()}
    try:
        existing = get_json("p04_hrr_v2", ident)
        existing_input = {k: v for k, v in existing.items() if k not in ("hrr_id", "created_at")}
        if existing_input != request.model_dump(mode="json"):
            raise HTTPException(409, detail={"code": "HRR_IMMUTABLE"})
        return existing
    except HTTPException as exc:
        if exc.status_code != 404: raise
    put_json("p04_hrr_v2", ident, record)
    return record


@evaluator.get("/graded/hrr-context/{run_id}")
def p04_hrr_context(run_id: str):
    run = get_json("runs_v2", run_id)
    if run.get("status") == "failed":
        raise HTTPException(422, detail={"code": "FAILED_RUN_HAS_NO_HRR_OUTPUT"})
    return {"run_id": run_id, "summary": run.get("summary") or "",
            "source_output_hash": digest(run.get("summary") or ""), "independent_rating_required": True}


@evaluator.get("/graded/hrr/{hrr_id}")
def get_p04_hrr(hrr_id: str):
    return get_json("p04_hrr_v2", hrr_id)


@evaluator.post("/graded/annotations")
def save_p04_annotation(request: P04Annotation):
    validate_storage_access()
    run = get_json("runs_v2", request.run_id)
    if run.get("status") != "completed":
        raise HTTPException(422, detail={"code": "NONCOMPLETED_RUN_NOT_QUALITY_SCORABLE", "run_status": run.get("status")})
    ref = get_p04_reference(run["snapshot_id"], request.reference_version)
    if request.reference_version != ref["reference_version"]:
        raise HTTPException(409, detail={"code": "REFERENCE_VERSION_MISMATCH"})
    if request.annotation_status == "complete" and not request.segmentation_complete:
        raise HTTPException(422, detail={"code": "COMPLETE_ANNOTATION_REQUIRES_COMPLETE_SEGMENTATION"})
    if request.annotation_status == "complete" and not request.claim_processing_complete:
        raise HTTPException(422, detail={"code": "COMPLETE_ANNOTATION_REQUIRES_COMPLETED_CLAIM_PROCESSING"})
    claim_ids = [c.get("claim_id") for c in request.claims]
    blank_ids = [index for index, value in enumerate(claim_ids) if not isinstance(value, str) or not value]
    duplicate_ids = sorted({value for value in claim_ids if isinstance(value, str) and value and claim_ids.count(value) > 1})
    if blank_ids or duplicate_ids:
        raise HTTPException(422, detail={"code": "INVALID_CLAIM_IDENTITIES",
                                         "blank_claim_indexes": blank_ids, "duplicate_claim_ids": duplicate_ids,
                                         "message": "Each claim needs a non-empty unique claim_id."})
    source_summary = run.get("summary") or ""
    if any(not isinstance(c.get("text"), str) or not c["text"] or c["text"] not in source_summary for c in request.claims):
        raise HTTPException(422, detail={"code": "ANNOTATED_CLAIM_NOT_FOUND_IN_SOURCE_SUMMARY"})
    for fid, assessment in request.ef_assessments.items():
        if any(cid not in set(claim_ids) for cid in assessment.claim_ids):
            raise HTTPException(422, detail={"code": "UNKNOWN_RELATED_CLAIM_ID", "fact_id": fid})
        if assessment.grade is not None and (isinstance(assessment.grade, bool) or assessment.grade not in (0, 1, 2, 3)):
            raise HTTPException(422, detail={"code": "INVALID_EF_GRADE", "fact_id": fid})
        if assessment.grade is not None:
            reference_fact = next((fact for fact in ref.get("expected_facts", []) if fact.get("fact_id") == fid), None)
            if reference_fact is None:
                raise HTTPException(422, detail={"code": "UNKNOWN_EF_ID", "fact_id": fid})
            allowed_grades = reference_fact.get("allowed_grades") or [0, 1, 2, 3]
            if assessment.grade not in allowed_grades:
                raise HTTPException(422, detail={"code": "EF_GRADE_NOT_ALLOWED", "fact_id": fid,
                                                  "allowed_grades": allowed_grades})
        if assessment.grade is not None and not assessment.reason.strip():
            raise HTTPException(422, detail={"code": "EF_REASON_REQUIRED", "fact_id": fid})
        if request.annotation_mode == "strict" and assessment.grade == 3 and any(
                c.get("conflicts_with_reference") is True and c.get("claim_id") in assessment.claim_ids
                for c in request.claims):
            raise HTTPException(422, detail={"code": "STRICT_CONFLICT_CANNOT_RECEIVE_FULL_GRADE", "fact_id": fid})
    assisted = request.annotation_provenance.get("completion_mode") == "assisted_after_auto"
    if request.annotation_provenance.get("source", "human") != "human":
        raise HTTPException(422, detail={"code": "AUTO_PROPOSALS_MUST_USE_SEPARATE_STORE"})
    final_provenance = None
    if request.annotation_mode == "final":
        provenance = request.annotation_provenance
        source_id = provenance.get("source_strict_annotation_id")
        retracted = provenance.get("retracted_claim_ids")
        if not source_id or not isinstance(retracted, list):
            raise HTTPException(422, detail={"code": "FINAL_REASSESSMENT_PROVENANCE_REQUIRED"})
        source = get_json("graded_annotations_v2", source_id)
        if (source.get("run_id") != request.run_id or source.get("annotator_id") != request.annotator_id or
                source.get("annotation_mode") != "strict" or source.get("reference_version") != request.reference_version or
                source.get("annotation_status") != "complete"):
            raise HTTPException(409, detail={"code": "FINAL_SOURCE_ANNOTATION_MISMATCH"})
        if set(retracted) & set(claim_ids):
            raise HTTPException(422, detail={"code": "RETRACTED_CLAIM_REMAINS_IN_FINAL_ANNOTATION"})
        source_claim_ids = {c.get("claim_id") for c in source.get("claims", [])}
        if not set(retracted) <= source_claim_ids:
            raise HTTPException(422, detail={"code": "UNKNOWN_RETRACTED_CLAIM_ID"})
        remaining_text = provenance.get("remaining_summary", "")
        if any(c.get("text") and c["text"] not in remaining_text for c in request.claims):
            raise HTTPException(422, detail={"code": "FINAL_CLAIMS_NOT_FOUND_IN_REMAINING_TEXT"})
        record_provenance = request.annotation_provenance.copy()
        record_provenance["assessed_remaining_text_hash"] = digest(remaining_text)
        final_provenance = record_provenance
    record = request.model_dump(mode="json")
    if final_provenance is not None:
        record["annotation_provenance"] = final_provenance
        source_summary = final_provenance.get("remaining_summary", "")
    else:
        source_summary = run.get("summary") or ""
    record.update(annotation_id=new_id("gradedann"), run_status=run["status"],
                  snapshot_id=run["snapshot_id"], scenario_id=run["scenario_id"], method=run["method"],
                  dataset_hash=ref["dataset_hash"], reference_hash=ref["reference_hash"],
                  generation_config_hash=digest({"manifest": run.get("method_manifest"), "config": run.get("config") or run.get("generation_config")}),
                  created_at=datetime.now(timezone.utc).isoformat())
    prior_annotations = [a for a in list_json("graded_annotations_v2") if a.get("run_id") == request.run_id
                         and a.get("annotator_id") == request.annotator_id and a.get("annotation_mode") == request.annotation_mode]
    record.update(workspace_contract_version=REVIEW_WORKSPACE_VERSION,
                  case_id=run.get("scenario_id"), snapshot_hash=load_snapshot(run["snapshot_id"]).get("provenance", {}).get("snapshot_hash"),
                  output_hash=digest(run.get("summary") or ""), assessed_source_hash=digest(source_summary), scoring_version=SCORER_VERSION,
                  evaluation_eligibility=ref.get("provenance", {}).get("reference_adoption", {}).get("status", "STANDARD_DEV"),
                  revision=max((a.get("revision", 1) for a in prior_annotations), default=0) + 1,
                  revision_of_annotation_id=request.revision_of_annotation_id,
                  revision_reason=request.revision_reason,
                  submitted_at=datetime.now(timezone.utc).isoformat())
    try:
        score_input = dict(record)
        hrr_id = "hrr_" + digest({"run_id": request.run_id, "annotator_id": request.annotator_id})[:16]
        hrr = None
        try:
            hrr = get_json("p04_hrr_v2", hrr_id)
        except HTTPException as exc:
            if exc.status_code != 404: raise
        run_refs = set()
        def collect_refs(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key.endswith("ref") or key.endswith("refs"):
                        if isinstance(item, str): run_refs.add(item)
                        elif isinstance(item, list): run_refs.update(x for x in item if isinstance(x, str))
                    collect_refs(item)
            elif isinstance(value, list):
                for item in value: collect_refs(item)
        collect_refs(run.get("generation_input") or {})
        collect_refs(run.get("operation_history") or [])
        for fact in ref.get("expected_facts", []):
            run_refs.update(x for x in fact.get("evidence_refs", []) if isinstance(x, str))
        for ql in ref.get("required_qualifications", []):
            run_refs.update(x for x in ql.get("evidence_refs", []) if isinstance(x, str))
        score_input["run_citation_ids"] = sorted(run_refs)
        score_input["source_summary"] = source_summary
        score_input["execution_status"] = run.get("status")
        grade_sources = ("human", "human_verified", "auto", "human_added", "human_corrected") if assisted else ("human", "human_verified")
        record["score"] = score_evaluation(ref, score_input, hrr=hrr, allowed_grade_sources=grade_sources)
        record["score_detail"] = _metric_details(ref, record, record["score"], hrr=hrr,
            identity={"case_id": run.get("scenario_id"), "baseline": run.get("method"), "run_id": run["run_id"],
                      "snapshot_id": run.get("snapshot_id"), "snapshot_hash": record.get("snapshot_hash"),
                      "output": run.get("summary"), "output_hash": record.get("output_hash"),
                      "annotation_id": record.get("annotation_id"), "annotation_revision": record.get("revision"),
                      "scope": load_snapshot(run["snapshot_id"]).get("frozen_scope")})
    except GradedEvaluationError as exc:
        raise HTTPException(422, detail={"code": "INVALID_P04_ANNOTATION", "message": str(exc)}) from exc
    put_json("graded_annotations_v2", record["annotation_id"], record)
    return record


@evaluator.post("/graded/workspace/submit")
def p04_workspace_submit(request: P04Annotation):
    validate_storage_access()
    assisted = request.annotation_provenance.get("completion_mode") == "assisted_after_auto"
    run, ref = _run_reference(request.run_id, reference_version=request.reference_version if assisted else None)
    if not ref or ref.get("split") != "DEV" or ref.get("reference_status") != "FROZEN":
        raise HTTPException(404, detail={"code": "DEV_FROZEN_REFERENCE_NOT_FOUND"})
    if run.get("status") != "completed":
        raise HTTPException(422, detail={"code": "NONCOMPLETED_RUN_NOT_QUALITY_SCORABLE", "run_status": run.get("status")})
    snapshot = load_snapshot(run["snapshot_id"])
    if request.workspace_contract_version != REVIEW_WORKSPACE_VERSION:
        raise HTTPException(422, detail={"code": "REVIEW_CONTRACT_VERSION_REQUIRED"})
    if request.annotation_mode == "strict" and request.source_summary != (run.get("summary") or ""):
        raise HTTPException(409, detail={"code": "ANNOTATION_OUTPUT_IDENTITY_MISMATCH"})
    if request.annotation_mode == "final" and (request.annotation_provenance.get("remaining_summary") != request.source_summary
            or not request.source_summary):
        raise HTTPException(409, detail={"code": "FINAL_OUTPUT_IDENTITY_MISMATCH"})
    hrr = _hrr_for(request.run_id, request.annotator_id)
    if assisted:
        auto_id = request.annotation_provenance.get("source_auto_evaluation_id")
        exposure = _assisted_auto_exposure(request.run_id, request.annotator_id, request.reference_version,
            ref.get("reference_hash"), digest(run.get("summary") or ""), auto_id)
        if (request.annotation_provenance.get("independent_before_auto") is not False or not exposure or
                request.annotation_provenance.get("reviewer_id") != request.annotator_id or
                not str(request.annotation_provenance.get("completion_reason", "")).strip()):
            raise HTTPException(409, detail={"code": "ASSISTED_COMPLETION_PROVENANCE_REQUIRED"})
        for claim in request.claims + request.excluded_claims:
            claim_provenance = claim.get("assisted_provenance", {})
            source = claim_provenance.get("label_source")
            if (source not in ("auto", "human_added", "human_corrected") or
                    claim_provenance.get("accepted") is not True or
                    claim_provenance.get("reviewer_id") != request.annotator_id or
                    not claim_provenance.get("review_reason") or
                    (source in ("auto", "human_corrected") and not claim_provenance.get("parent_proposal_id"))):
                raise HTTPException(422, detail={"code": "ASSISTED_CLAIM_PROVENANCE_REQUIRED", "claim_id": claim.get("claim_id")})
        for fid, assessment in request.ef_assessments.items():
            if assessment.grade is not None:
                provenance = assessment.provenance
                if (provenance.get("source") not in ("auto", "human_added", "human_corrected") or
                        provenance.get("reviewer_id") != request.annotator_id or not provenance.get("review_reason") or
                        (provenance.get("source") in ("auto", "human_corrected") and not provenance.get("parent_proposal_id"))):
                    raise HTTPException(422, detail={"code": "ASSISTED_EF_PROVENANCE_REQUIRED", "fact_id": fid})
        if hrr and hrr.get("source_output_hash") != digest(run.get("summary") or ""):
            raise HTTPException(409, detail={"code": "HRR_OUTPUT_IDENTITY_MISMATCH"})
    elif not hrr or hrr.get("source_output_hash") != digest(run.get("summary") or ""):
        raise HTTPException(409, detail={"code": "INDEPENDENT_HRR_REQUIRED_BEFORE_REFERENCE_REVIEW"})
    previous = _latest_case_human(run, ref, request.annotator_id)
    if previous:
        if request.revision_of_annotation_id != previous.get("annotation_id") or not (request.revision_reason or "").strip():
            raise HTTPException(409, detail={"code": "REVISION_PROVENANCE_REQUIRED", "latest_annotation_id": previous.get("annotation_id")})
    elif request.revision_of_annotation_id or request.revision_reason:
        raise HTTPException(422, detail={"code": "FIRST_SUBMISSION_CANNOT_REFERENCE_PRIOR_ANNOTATION"})
    auto_viewed = any(x.get("run_id") == request.run_id and x.get("annotator_id") == request.annotator_id
                      for x in list_json("graded_auto_exposures_v2"))
    if auto_viewed and previous and request.annotation_provenance.get("independent_before_auto") is True:
        raise HTTPException(422, detail={"code": "POST_AUTO_REVISION_CANNOT_CLAIM_INDEPENDENCE"})
    if request.reference_version != ref.get("reference_version"):
        raise HTTPException(409, detail={"code": "REFERENCE_VERSION_MISMATCH"})
    generator_claims = run.get("claims", [])
    assessed_text = request.source_summary or ""
    actual_by_text = {c.get("text"): c for c in generator_claims if isinstance(c, dict) and isinstance(c.get("text"), str)}
    ids = [c.get("claim_id") for c in request.claims + request.excluded_claims]
    blank_ids = [index for index, value in enumerate(ids) if not isinstance(value, str) or not value]
    duplicate_ids = sorted({value for value in ids if isinstance(value, str) and value and ids.count(value) > 1})
    if blank_ids or duplicate_ids:
        raise HTTPException(422, detail={"code": "INVALID_CLAIM_IDENTITIES",
                                         "blank_claim_indexes": blank_ids, "duplicate_claim_ids": duplicate_ids,
                                         "message": "Each factual/excluded claim needs a non-empty unique claim_id across the submission."})
    for claim in request.claims + request.excluded_claims:
        text, start, end = claim.get("text"), claim.get("start"), claim.get("end")
        if (not isinstance(text, str) or type(start) is not int or type(end) is not int or start < 0 or end <= start
                or end > len(assessed_text) or assessed_text[start:end] != text):
            raise HTTPException(422, detail={"code": "ANNOTATED_CLAIM_NOT_EXACT_SOURCE_SPAN", "claim_id": claim.get("claim_id")})
    factual = request.claims
    if request.annotation_status == "complete":
        numerical_conflicts = numerical_reference_conflicts(factual, run)
        if numerical_conflicts:
            raise HTTPException(422, detail={"code": "HUMAN_NUMERICAL_STATUS_CONFLICTS_WITH_REFERENCE",
                                              "conflicts": numerical_conflicts})
    if request.annotation_status == "complete":
        for claim in factual:
            if claim.get("classification") not in ("S", "U", "C") or claim.get("scope_status") not in ("IN", "OUT", "UNASSESSABLE"):
                raise HTTPException(422, detail={"code": "FACTUAL_CLAIM_PROCESSING_INCOMPLETE", "claim_id": claim.get("claim_id")})
            if type(claim.get("quantitative")) is not bool or claim.get("numerical_status") not in ("correct", "incorrect", "unverifiable"):
                raise HTTPException(422, detail={"code": "FACTUAL_NUMERIC_REVIEW_INCOMPLETE", "claim_id": claim.get("claim_id")})
        for excluded in request.excluded_claims:
            if excluded.get("factual_status") not in ("nonfactual", "context_only", "duplicate") or not (excluded.get("exclusion_reason") or "").strip():
                raise HTTPException(422, detail={"code": "EXCLUSION_REASON_REQUIRED", "claim_id": excluded.get("claim_id")})
    for claim in factual:
        attached = actual_by_text.get(claim.get("text"), {}).get("supporting_refs", [])
        checks = claim.get("citation_checks", [])
        if claim.get("citation_review_status") == "assessed":
            checked = [x.get("citation_id") for x in checks if isinstance(x, dict)]
            if set(checked) != set(attached) or len(checked) != len(set(checked)):
                raise HTTPException(status_code=422, detail={"code": "CITATION_CHECKS_MUST_MATCH_GENERATOR_ATTACHMENTS", "claim_id": claim.get("claim_id"), "attached": attached})
        elif request.annotation_status == "complete" and ref.get("citation_policy") == "all_factual":
            raise HTTPException(status_code=422, detail={"code": "CITATION_REVIEW_REQUIRED", "claim_id": claim.get("claim_id")})
    for fid, assessment in request.ef_assessments.items():
        if assessment.grade == 0 and not assessment.claim_ids and not assessment.supporting_spans and assessment.omission_confirmed is not True:
            raise HTTPException(status_code=422, detail={"code": "GRADE_ZERO_OMISSION_CONFIRMATION_REQUIRED", "fact_id": fid})
        if assessment.grade is None and assessment.status != "incomplete":
            raise HTTPException(status_code=422, detail={"code": "UNRESOLVED_EF_MUST_BE_INCOMPLETE", "fact_id": fid})
    result = save_p04_annotation(request)
    result["snapshot_hash"] = snapshot.get("provenance", {}).get("snapshot_hash")
    return result


@evaluator.get("/graded/workspace/comparison/{run_id}/{annotator_id}")
def p04_workspace_comparison(run_id: str, annotator_id: str):
    run, ref = _run_reference(run_id)
    human = _latest_case_human(run, ref, annotator_id)
    if not human:
        raise HTTPException(404, detail={"code": "HUMAN_SUBMISSION_NOT_FOUND"})
    if human.get("annotation_status") != "complete" or human.get("annotation_mode") != "strict":
        raise HTTPException(409, detail={"code": "HUMAN_ANNOTATION_NOT_COMPARABLE", "annotation_status": human.get("annotation_status"), "annotation_mode": human.get("annotation_mode")})
    if not any(x.get("run_id") == run_id and x.get("annotator_id") == annotator_id
               and x.get("annotation_id") == human.get("annotation_id") for x in list_json("graded_auto_exposures_v2")):
        raise HTTPException(409, detail={"code": "AUTO_NOT_REVEALED_AFTER_INDEPENDENT_SUBMISSION"})
    auto = _latest_auto_report(run_id, ref) if ref else None
    identity_matches = bool(ref and auto and auto.get("run_id") == run_id
                            and auto.get("snapshot_id") == run.get("snapshot_id")
                            and auto.get("auto_assessment", {}).get("execution_status", auto.get("execution_status")) == auto.get("execution_status")
                            and auto.get("auto_evaluation_version") == AUTO_REPORT_VERSION
                            and auto.get("score", {}).get("scorer_version") == SCORER_VERSION
                            and human.get("scoring_version") == SCORER_VERSION
                            and auto.get("annotation_mode") == human.get("annotation_mode") == "strict"
                            and human.get("reference_hash") == ref.get("reference_hash")
                            and auto.get("reference_identity", {}).get("reference_hash") == ref.get("reference_hash")
                            and auto.get("source_identity", {}).get("run_id", run_id) == run_id
                            and auto.get("source_identity", {}).get("snapshot_id", run.get("snapshot_id")) == run.get("snapshot_id")
                            and auto.get("source_identity", {}).get("snapshot_hash") == run.get("source_snapshot_hash")
                            and auto.get("source_identity", {}).get("output_hash") == digest(run.get("summary") or "")
                            and human.get("output_hash") == digest(run.get("summary") or "")
                            and human.get("snapshot_hash") == run.get("source_snapshot_hash"))
    if not identity_matches:
        state = latest_auto_state(run_id, digest(run.get("summary") or ""),
                                  ref.get("reference_hash") if ref else None, ref) if ref else None
        reason = (state.get("blocked_reason") if state and state.get("error_type") == "StaleAutoJobReport" else None)
        reason = reason or ("No compatible Auto report exists for this exact run, output, snapshot, and frozen reference."
                            if not auto else "The saved Auto report does not match the required run, output, snapshot, reference, scorer, and strict-mode identities.")
        return {"contract_version": REVIEW_WORKSPACE_VERSION, "run_id": run_id,
                "claim_alignment_policy_version": CLAIM_ALIGNMENT_POLICY_VERSION,
                "output_hash": human.get("output_hash"), "snapshot_hash": human.get("snapshot_hash"),
                "reference_version": ref.get("reference_version") if ref else None,
                "reference_hash": ref.get("reference_hash") if ref else None,
                "auto_evaluation_id": auto.get("evaluation_id") if auto else None,
                "human_annotation_id": human.get("annotation_id"),
                "auto_status": auto.get("execution_status", auto.get("status")) if auto else "unavailable",
                "human_status": human.get("annotation_status"), "valid_pair": False, "reason": reason,
                "ef_comparison": [], "claim_alignment": [], "unmatched_claims": [], "metric_comparison": {},
                "excluded_cases": [], "comparison_count": 0}
    auto_efs = auto.get("ef_assessments", {})
    human_efs = human.get("ef_assessments", {})
    ef_comparison = []
    for fact in ref.get("expected_facts", []):
        fid = fact["fact_id"]; aa = auto_efs.get(fid, {}); hh = human_efs.get(fid, {})
        valid = (aa.get("status") == "complete" and hh.get("status") == "complete"
                 and type(aa.get("grade")) is int and type(hh.get("grade")) is int)
        ef_comparison.append({"fact_id": fid, "auto_grade": aa.get("grade"), "auto_status": aa.get("status", "unavailable"),
                              "auto_reason": aa.get("reason"), "human_grade": hh.get("grade"), "human_status": hh.get("status", "unavailable"),
                              "human_reason": hh.get("reason"), "difference": hh.get("grade") - aa.get("grade") if valid else None,
                              "comparison_status": "comparable" if valid else "unavailable", "notes": hh.get("notes", "")})
    output = run.get("summary") or ""
    expected_source = {"run_id": run_id, "snapshot_id": run.get("snapshot_id"),
                       "snapshot_hash": run.get("source_snapshot_hash"),
                       "output_hash": digest(output), "reference_hash": ref.get("reference_hash")}
    auto_claims = auto.get("auto_assessment", {}).get("claims", []) + auto.get("auto_assessment", {}).get("excluded_claims", [])
    human_claims = human.get("claims", []) + human.get("excluded_claims", [])
    auto_views = [_canonical_review_claim(claim, expected_source, output, owner="auto", report=auto)
                  for claim in auto_claims if isinstance(claim, dict)]
    human_views = [_canonical_review_claim(claim, expected_source, output, owner="human", report=human)
                   for claim in human_claims if isinstance(claim, dict)]
    claim_alignment = []
    for human_view in human_views:
        matches, match_type = _claim_alignment_candidates(human_view, auto_views)
        status = "aligned" if len(matches) == 1 else "ambiguous" if len(matches) > 1 else "unmatched"
        claim_alignment.append({"human_claim_id": human_view.get("claim_id"), "text": human_view.get("text"),
                                "start": human_view.get("start"), "end": human_view.get("end"),
                                "human_span": {"start": human_view.get("start"), "end": human_view.get("end")},
                                "normalized_source_span": ({"start": human_view.get("normalized_start"),
                                                             "end": human_view.get("normalized_end")}
                                                            if human_view.get("valid") else None),
                                "auto_candidate_ids": [x.get("claim_id") for x in matches], "status": status,
                                "match_type": match_type,
                                "auto_candidate_spans": [{"claim_id": x.get("claim_id"),
                                                          "start": x.get("start"), "end": x.get("end"),
                                                          "text": x.get("text")} for x in matches],
                                "alignment_reason": (("exact_source_identity_span_and_text" if match_type == "exact" else
                                                      "same_occurrence_after_boundary_normalization") if status == "aligned" else
                                                     "multiple_exact_candidates" if status == "ambiguous" and match_type == "exact" else
                                                     "multiple_normalized_candidates" if status == "ambiguous" else
                                                     human_view.get("invalid_reason") or "no_exact_or_same_occurrence_candidate"),
                                "auto_classification": matches[0].get("classification") if len(matches) == 1 else None,
                                "human_classification": human_view.get("classification"), "notes": human_view.get("notes", "")})
    auto_metrics = auto.get("score", {}).get("metrics", {})
    human_metrics = human.get("score", {}).get("metrics", {})
    metric_diff = {}
    for key in REVIEW_METRIC_CATALOGUE:
        aa, hh = auto_metrics.get(key, {}), human_metrics.get(key, {})
        comparable = aa.get("status") == "complete" and hh.get("status") == "complete" and isinstance(aa.get("value"), (int, float)) and isinstance(hh.get("value"), (int, float))
        metric_diff[key] = {"auto": aa, "human": hh, "difference": hh["value"] - aa["value"] if comparable else None,
                            "status": "comparable" if comparable else "unavailable",
                            "reason": None if comparable else "One or both official metric values are unavailable or incomplete."}
    return {"contract_version": REVIEW_WORKSPACE_VERSION, "run_id": run_id, "case_id": run.get("scenario_id"),
            "claim_alignment_policy_version": CLAIM_ALIGNMENT_POLICY_VERSION,
            "output_hash": human.get("output_hash"), "snapshot_hash": human.get("snapshot_hash"),
            "reference_version": ref.get("reference_version"), "reference_hash": ref.get("reference_hash"),
            "auto_evaluation_id": auto.get("evaluation_id"), "human_annotation_id": human.get("annotation_id"),
            "auto_status": auto.get("execution_status", auto.get("status")), "human_status": human.get("annotation_status"),
            "valid_pair": identity_matches, "ef_comparison": ef_comparison, "claim_alignment": claim_alignment,
            "unmatched_claims": [x for x in claim_alignment if x["status"] != "aligned"], "metric_comparison": metric_diff,
            "excluded_cases": [], "comparison_count": 1}


def _immutable_store(category: str, ident: str, value: dict):
    try:
        existing = get_json(category, ident)
    except HTTPException as exc:
        if exc.status_code != 404: raise
        put_json(category, ident, value)
        return
    if existing != value:
        raise HTTPException(409, detail={"code": "BUNDLE_ID_COLLISION", "category": category, "id": ident})


_AUTO_REVIEW_PAYLOAD_KEYS = {
    "raw_response", "raw_judgment_response", "raw_output", "parsed_response", "parsed_judgment",
    "auto_judgment", "judgment", "judgment_result", "judgment_response", "auto_assessment",
    "ef_assessments", "qualification_assessments", "claims", "excluded_claims", "request_audit",
    "request_input", "request_body", "serialized_request", "prompt", "messages", "content",
    "provider_error_body", "response_body", "response_text", "model_output", "validation",
    "grade", "classification", "factual_status", "numerical_status", "quantitative", "scope_status",
    "citation_checks", "supporting_spans", "claim_ids", "evidence_refs", "relevance", "reason",
}
_AUTO_REVIEW_PAYLOAD_KEYS_NORMALIZED = {x.replace("_", "") for x in _AUTO_REVIEW_PAYLOAD_KEYS}


def _withhold_auto_payloads(value):
    """Return an export-only copy with Auto-stage content payloads withheld."""
    withheld_paths = []

    def visit(node, path=""):
        if isinstance(node, dict):
            result = {}
            for key, child in node.items():
                normalized = str(key).casefold().replace("_", "").replace("-", "")
                if normalized in _AUTO_REVIEW_PAYLOAD_KEYS_NORMALIZED and child is not None:
                    child_path = f"{path}.{key}" if path else str(key)
                    withheld_paths.append(child_path)
                    result[key] = None
                    result[f"{key}_export_status"] = {"status": "withheld",
                        "reason": "Auto judgment and stage payloads remain hidden until this annotator submits an independent complete strict review for this exact run/output/reference."}
                else:
                    result[key] = visit(child, f"{path}.{key}" if path else str(key))
            return result
        if isinstance(node, list):
            return [visit(item, f"{path}[{index}]") for index, item in enumerate(node)]
        return node

    redacted = visit(value)
    return redacted, withheld_paths


def _experiment_audit_package(run, snapshot, reference, evidence, auto_reports, human_annotations, hrr_records,
                             *, auto_report_availability=None, auto_payload_gate_open=False, annotator_id=None):
    run_id = run.get("run_id")
    generation = deepcopy(run.get("experiment_trace"))
    if not isinstance(generation, dict):
        generation = {"version": "generation-request-trace-unavailable-v1",
                      "status": "historical_trace_unavailable", "requests": [],
                      "resource_ledger": {"status": "unknown",
                          "reason": "This saved run predates complete generation request tracing."}}
    elif generation.get("version") == "generation-request-trace-v1" and isinstance(generation.get("requests"), list):
        requests = generation["requests"]
        full_usage = bool(requests) and all(isinstance(x.get("usage"), dict) and
            all(isinstance(x["usage"].get(k), int) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
            for x in requests)
        generation["resource_ledger"] = {"schema_version": "p04-resource-ledger-v1-legacy-derived",
            "status": "reported_from_saved_request_records" if full_usage else "usage_partial_or_unreported",
            "request_source": "generation.experiment_trace.requests only; mirrored operation history/final trace copies excluded",
            "logical_calls": sum(1 for x in requests if int(x.get("http_attempts", 0) or 0) > 0),
            "actual_http_attempts": sum(int(x.get("http_attempts", 0) or 0) for x in requests),
            "retries": sum(int(x.get("retries", 0) or 0) for x in requests),
            "prompt_tokens": sum(x["usage"]["prompt_tokens"] for x in requests) if full_usage else None,
            "completion_tokens": sum(x["usage"]["completion_tokens"] for x in requests) if full_usage else None,
            "total_tokens": sum(x["usage"]["total_tokens"] for x in requests) if full_usage else None,
            "usage_status": "reported" if full_usage else "partial" if any(x.get("usage") for x in requests) else "unknown",
            "configured_run_budget": {"max_steps": run.get("config", {}).get("max_steps"),
                "max_provider_calls": run.get("config", {}).get("max_steps", 0) + 1 if run.get("method") == "B3" else 1,
                "max_tokens": None, "time_limit_seconds": None,
                "unknown_reasons": ["Legacy run did not record token or time budgets."]},
            "cost": {"value": None, "status": "unavailable", "reason": "No pricing basis or billed amount was saved."}}
        generation["audit_completeness"] = {"status": "partial_historical_trace",
            "source_trace_version": generation.get("version"),
            "unavailable": ["adapter-built request settings/response-format envelope", "provider response ID when not captured",
                            "prompt template source hash when not captured", "per-request stable request/attempt IDs"],
            "note": "Saved prompt/messages and input are historical records. No prompt was reconstructed."}
    auto_stages, auto_ledgers = [], []
    diagnostics_ids = set()
    for report in auto_reports:
        request_ledger = report.get("request_ledger")
        if not isinstance(request_ledger, dict):
            stage_usage = []
            for stage_name, log_name in (("auto_claim_extraction", "evaluator_log"),
                                         ("auto_semantic_ef_qualification_citation_judgment", "auto_judgment_log")):
                log = report.get(log_name) or {}
                cache_status = log.get("cache_status", "unknown")
                calls = int(log.get("provider_calls", 0) or 0)
                usage = log.get("usage")
                reused = calls == 0 and bool(usage)
                stage_usage.append({"stage": stage_name, "prompt_version": log.get("prompt_version"),
                    "provider": log.get("provider"), "model": log.get("model"),
                    "fresh_calls": calls, "http_attempts": log.get("http_attempts"),
                    "cache_status": cache_status, "usage": usage,
                    "usage_disposition": "reused_original_usage" if reused else "fresh_usage" if calls else "unknown"})
            fresh = [x for x in stage_usage if x["usage_disposition"] == "fresh_usage"]
            tokens_known = bool(fresh) and all(isinstance(x.get("usage"), dict) and
                all(isinstance(x["usage"].get(k), int) for k in ("prompt_tokens", "completion_tokens", "total_tokens")) for x in fresh)
            request_ledger = {"schema_version": "p04-ai-request-ledger-partial-legacy-v1",
                "status": "partial_historical_trace", "reason": "Stage usage and versions were saved, but exact rendered prompts/messages and request inputs were not.",
                "requests": [], "stage_usage": stage_usage,
                "fresh_resources": {"logical_calls": sum(x["fresh_calls"] for x in stage_usage),
                    "actual_http_attempts": sum(int(x.get("http_attempts") or 0) for x in stage_usage if x["fresh_calls"]),
                    "prompt_tokens": sum(x["usage"]["prompt_tokens"] for x in fresh) if tokens_known else None,
                    "completion_tokens": sum(x["usage"]["completion_tokens"] for x in fresh) if tokens_known else None,
                    "total_tokens": sum(x["usage"]["total_tokens"] for x in fresh) if tokens_known else None,
                    "usage_status": "reported" if tokens_known else "unknown" if not fresh else "partial"},
                "reused_resources": {"original_usage": {x["stage"]: x["usage"] for x in stage_usage
                                                            if x["usage_disposition"] == "reused_original_usage"}},
                "offline_replay": bool(report.get("cache_provenance", {}).get("replay_mode") or
                                        report.get("cache_provenance", {}).get("extraction") == "REPLAY_SOURCE_RESPONSE"),
                "cost": {"value": None, "status": "unavailable", "reason": "No pricing basis or actual billing amount was saved."}}
        for trace in request_ledger.get("requests", []):
            if isinstance(trace, dict):
                detail = trace.get("request_audit") or {}
                response = detail.get("response") or {}
                diagnostics_ids.update((trace.get("local_diagnostic_id"), response.get("local_diagnostic_id")))
        auto_stages.append({"evaluation_id": report.get("evaluation_id"),
            "evaluation_version": report.get("auto_evaluation_version"),
            "source_identity": report.get("source_identity"),
            "reference_identity": report.get("reference_identity"),
            "request_ledger": request_ledger,
            "extraction_log": report.get("evaluator_log"),
            "judgment_log": report.get("auto_judgment_log"),
            "raw_extraction_response": report.get("evaluator_log", {}).get("raw_response"),
            "raw_judgment_response": report.get("raw_judgment_response"),
            "parsed_judgment": report.get("auto_judgment"),
            "validation": {"extraction_error": report.get("evaluator_log", {}).get("error"),
                           "judgment_error": report.get("auto_judgment_log", {}).get("error")},
            "metric_details": report.get("score_detail")})
        auto_ledgers.append({"evaluation_id": report.get("evaluation_id"),
            "generation_identity": report.get("generation_identity"),
            "resource_ledger": request_ledger.get("fresh_resources", {
                "status": "unknown", "reason": "No fresh-resource totals were persisted for this historical report."}),
            "reused_resources": request_ledger.get("reused_resources"),
            "offline_replay": request_ledger.get("offline_replay", bool(report.get("cache_provenance", {}).get("replay_mode")))})
    for value in (run.get("error_diagnostics") or {},):
        def collect(node):
            if isinstance(node, dict):
                for key, child in node.items():
                    if key.endswith("diagnostic_id") and isinstance(child, str): diagnostics_ids.add(child)
                    collect(child)
            elif isinstance(node, list):
                for child in node: collect(child)
        collect(value)
    evidence_map = {item.get("evidence_id"): item.get("value") for item in evidence if isinstance(item, dict)}
    auto_details = {}
    for report in auto_reports:
        def collect_report_ids(node):
            if isinstance(node, dict):
                for key, child in node.items():
                    if key.endswith("diagnostic_id") and isinstance(child, str): diagnostics_ids.add(child)
                    collect_report_ids(child)
            elif isinstance(node, list):
                for child in node: collect_report_ids(child)
        collect_report_ids(report)
        auto_details[report.get("evaluation_id")] = _metric_details(reference, report.get("auto_assessment", {}),
                report.get("score", {}), identity={"case_id": run.get("scenario_id"), "baseline": run.get("method"),
                    "run_id": run_id, "snapshot_id": run.get("snapshot_id"),
                    "snapshot_hash": snapshot.get("provenance", {}).get("snapshot_hash"),
                    "output": run.get("summary"), "output_hash": digest(run.get("summary") or ""),
                    "evaluation_id": report.get("evaluation_id"), "assessment_source": "auto",
                    "rating_stage_identity": _auto_rating_stage_identity(report), "scope": snapshot.get("frozen_scope")},
                evidence=evidence_map)
    for stage in auto_stages:
        stage["metric_details"] = auto_details.get(stage.get("evaluation_id"))
    human_details = []
    for annotation in human_annotations:
        human_hrr = next((x for x in hrr_records if x.get("run_id") == run_id and
                          x.get("annotator_id") == annotation.get("annotator_id")), None)
        detail = _metric_details(reference, annotation, annotation.get("score", {}), hrr=human_hrr,
            identity={"case_id": run.get("scenario_id"), "baseline": run.get("method"), "run_id": run_id,
                      "snapshot_id": run.get("snapshot_id"), "snapshot_hash": annotation.get("snapshot_hash"),
                      "output": run.get("summary"), "output_hash": annotation.get("output_hash"),
                      "annotation_id": annotation.get("annotation_id"), "annotation_revision": annotation.get("revision"),
                      "scope": snapshot.get("frozen_scope")}, evidence=evidence_map)
        human_details.append({"annotation_id": annotation.get("annotation_id"), "revision": annotation.get("revision"),
                              "assessment_source": annotation.get("annotation_provenance", {}).get("source", "human"),
                              "independence": annotation.get("annotation_provenance", {}).get("independent_before_auto"),
                              "metric_details": detail})
    artifacts = []
    def artifact(path, value):
        artifacts.append({"path": path, "sha256": digest(value), "status": "included"})
    cache_records = [{"storage_id": ident, "record": deepcopy(x)} for ident, x in list_json_with_ids("auto_eval_cache_v2")
                     if x.get("run_id") == run_id]
    def collect_diagnostic_ids(node):
        if isinstance(node, dict):
            for key, child in node.items():
                if key.endswith("diagnostic_id") and isinstance(child, str):
                    diagnostics_ids.add(child)
                collect_diagnostic_ids(child)
        elif isinstance(node, list):
            for child in node:
                collect_diagnostic_ids(child)
    for cache in cache_records:
        collect_diagnostic_ids(cache.get("record"))
    diagnostics = [deepcopy(x) for x in list_json("provider_diagnostics") if x.get("diagnostic_id") in diagnostics_ids]
    withheld_auto_payload_paths = []
    payload_gate_reason = ("Independent complete strict Human submission for this annotator and exact run/output/reference is not present."
                           if not auto_payload_gate_open else None)
    if not auto_payload_gate_open:
        for cache in cache_records:
            redacted, paths = _withhold_auto_payloads(cache.get("record"))
            cache["record"] = redacted
            cache["export_gate"] = {"status": "withheld", "reason": payload_gate_reason,
                                    "withheld_payload_count": len(paths)}
            withheld_auto_payload_paths.extend(f"cache:{cache['storage_id']}:{path}" for path in paths)
        for diagnostic in diagnostics:
            redacted, paths = _withhold_auto_payloads(diagnostic)
            diagnostic.clear()
            diagnostic.update(redacted)
            diagnostic["export_gate"] = {"status": "withheld", "reason": payload_gate_reason,
                                         "withheld_payload_count": len(paths)}
            withheld_auto_payload_paths.extend(f"diagnostic:{diagnostic.get('diagnostic_id')}:{path}" for path in paths)
    gate_record = {"status": "open" if auto_payload_gate_open else "withheld",
        "annotator_id": annotator_id, "reason": payload_gate_reason,
        "withheld_payload_count": len(withheld_auto_payload_paths),
        "withheld_paths": withheld_auto_payload_paths}
    artifact("case.run.summary", run.get("summary"))
    artifact("case.snapshot", snapshot)
    artifact("case.frozen_reference", reference)
    artifact("case.evidence", evidence)
    artifact("case.generation_trace", generation)
    for report in auto_reports: artifact(f"case.auto_reports/{report.get('evaluation_id')}", report)
    for annotation in human_annotations: artifact(f"case.human_annotations/{annotation.get('annotation_id')}", annotation)
    for hrr in hrr_records: artifact(f"case.hrr_records/{hrr.get('hrr_id')}", hrr)
    for cache in cache_records: artifact(f"case.auto_eval_cache/{cache['storage_id']}", cache)
    for diagnostic in diagnostics: artifact(f"case.provider_diagnostics/{diagnostic.get('diagnostic_id')}", diagnostic)
    return {"schema_version": "p04-experiment-audit-v1",
        "identity": {"case_id": run.get("scenario_id"), "baseline": run.get("method"), "run_id": run_id,
                     "provider": run.get("provider"), "model": run.get("model"),
                     "dataset_id": snapshot.get("identity", {}).get("dataset_id"),
                     "dataset_hash": snapshot.get("identity", {}).get("dataset_hash"),
                     "snapshot_id": run.get("snapshot_id"), "snapshot_hash": snapshot.get("provenance", {}).get("snapshot_hash"),
                     "output_hash": digest(run.get("summary") or ""), "reference_version": reference.get("reference_version"),
                     "reference_hash": reference.get("reference_hash")},
        "generation": generation,
        "auto_evaluations": auto_stages,
        "auto_report_availability": auto_report_availability or {"status": "included", "report_count": len(auto_reports)},
        "auto_payload_export_gate": gate_record,
        "human_metric_details": human_details,
        "resource_ledgers": {"generation": generation.get("resource_ledger"),
                             "evaluation": auto_ledgers,
                             "phases_are_separate": True},
        "auto_stage_cache_records": cache_records,
        "provider_diagnostics": diagnostics,
        "source_artifacts": {"dataset": {"included": False,
            "filename": snapshot.get("identity", {}).get("dataset_id"),
            "sha256": snapshot.get("identity", {}).get("dataset_hash"),
            "reason": "Large immutable source data is referenced by identity/hash and is not embedded."}},
        "provider_diagnostic_ids": sorted(x for x in diagnostics_ids if x),
        "artifact_manifest": artifacts}


@evaluator.get("/graded/workspace/bundles/{run_id}")
def p04_workspace_export_bundle(run_id: str, annotator_id: str, reference_version: str | None = None):
    run, ref = _run_reference(run_id, reference_version=reference_version)
    if not ref or ref.get("split") != "DEV": raise HTTPException(404, detail={"code": "DEV_CASE_NOT_FOUND"})
    snapshot = get_json("snapshots_v2", run["snapshot_id"])
    auto = _latest_auto_report(run_id, ref)
    retrospective_only = ref.get("provenance", {}).get("reference_adoption", {}).get("status") == "RETROSPECTIVE_DEV_ONLY"
    output_hash = digest(run.get("summary") or "")
    adoption = ref.get("provenance", {}).get("reference_adoption", {})
    source_ref_link = adoption.get("source_reference", {})
    source_reference = next((item for item in list_json("graded_references_v2")
                             if item.get("snapshot_id") == source_ref_link.get("snapshot_id")
                             and item.get("reference_version") == source_ref_link.get("reference_version")
                             and item.get("reference_hash") == source_ref_link.get("reference_hash")), None) if source_ref_link else None
    all_run_auto = [r for r in _unique_auto_reports(list_json("auto_evaluations_v2")) if r.get("run_id") == run_id]
    available_auto, incompatible_auto = [], []
    for report in all_run_auto:
        reasons = []
        source_identity = report.get("source_identity", {})
        if report.get("snapshot_id") != run.get("snapshot_id"): reasons.append("snapshot_id_mismatch_or_missing")
        if source_identity.get("run_id") not in (None, run_id): reasons.append("source_run_id_mismatch")
        if source_identity.get("snapshot_hash") not in (None, run.get("source_snapshot_hash")): reasons.append("source_snapshot_hash_mismatch")
        if source_identity.get("output_hash") != output_hash: reasons.append("output_hash_mismatch")
        report_reference_hash = report.get("reference_identity", {}).get("reference_hash")
        if report_reference_hash != ref.get("reference_hash") and not (not retrospective_only and not report.get("auto_evaluation_version")):
            reasons.append("reference_hash_mismatch")
        if reasons:
            incompatible_auto.append({"evaluation_id": report.get("evaluation_id"), "reasons": reasons})
        else:
            available_auto.append(report)
    available_auto.sort(key=lambda x: (x.get("created_at", ""), x.get("evaluation_id", "")))
    human_annotations = [a for a in list_json("graded_annotations_v2") if a.get("run_id") == run_id
                         and a.get("annotator_id") == annotator_id
                         and a.get("reference_hash") == ref.get("reference_hash") and a.get("output_hash") == output_hash]
    independently_submitted = any(a.get("annotation_status") == "complete" and a.get("annotation_mode") == "strict"
                                   and a.get("submitted_at") for a in human_annotations)
    identity_compatible_auto_count = len(available_auto)
    if not independently_submitted:
        auto, available_auto = None, []
    else:
        export_evidence = {x["evidence_id"]: x["value"] for x in _bundle_evidence(snapshot, ref, run)}
        audited_reports = []
        for original in available_auto:
            report = deepcopy(original)
            report["score_detail"] = _metric_details(ref, report.get("auto_assessment", {}), report.get("score", {}),
                identity={"case_id": run.get("scenario_id"), "baseline": run.get("method"), "run_id": run_id,
                    "snapshot_id": run.get("snapshot_id"), "snapshot_hash": run.get("source_snapshot_hash"),
                    "output": run.get("summary"), "output_hash": output_hash, "evaluation_id": report.get("evaluation_id"),
                    "assessment_source": "auto", "rating_stage_identity": _auto_rating_stage_identity(report),
                    "scope": snapshot.get("frozen_scope")}, evidence=export_evidence)
            audited_reports.append(report)
        available_auto = audited_reports
        auto = next((x for x in available_auto if auto and x.get("evaluation_id") == auto.get("evaluation_id")), None)
    drafts = [d for d in list_json("graded_drafts_v2") if d.get("run_id") == run_id and d.get("annotator_id") == annotator_id
              and d.get("reference_hash") == ref.get("reference_hash") and d.get("output_hash") == output_hash
              and d.get("snapshot_hash") == snapshot.get("provenance", {}).get("snapshot_hash")]
    hrr_records = [x for x in list_json("p04_hrr_v2") if x.get("run_id") == run_id and x.get("annotator_id") == annotator_id]
    bundle = {"bundle_type": "p04-review-handoff", "bundle_version": 2,
              "contract_version": REVIEW_WORKSPACE_VERSION,
              "audit_schema_version": "p04-experiment-audit-v1",
              "manifest": {"case_id": run.get("scenario_id"), "run_id": run_id, "annotator_id": annotator_id,
                           "output_hash": output_hash,
                           "snapshot_hash": snapshot.get("provenance", {}).get("snapshot_hash"),
                           "reference_version": ref.get("reference_version"), "reference_hash": ref.get("reference_hash"),
                           "reference_provenance_hash": digest(ref.get("provenance", {})),
                           "reference_adoption_status": ref.get("provenance", {}).get("reference_adoption", {}).get("status"),
                           "evidence_hash": digest(_bundle_evidence(snapshot, ref, run)),
                           "auto_evaluation_ids": [auto["evaluation_id"]] if auto else [],
                           "dataset_included": False, "offline_review_ready": True},
              "case": {"run": run, "snapshot": snapshot, "frozen_reference": ref,
                       "source_reference": source_reference,
                       "evidence": _bundle_evidence(snapshot, ref, run),
                       "auto_reports": available_auto, "latest_comparable_auto_evaluation_id": auto.get("evaluation_id") if auto else None,
                       "human_annotations": human_annotations,
                       "drafts": drafts, "hrr_records": hrr_records,
                       "experiment_audit": _experiment_audit_package(run, snapshot, ref,
                           _bundle_evidence(snapshot, ref, run), available_auto, human_annotations, hrr_records,
                           auto_payload_gate_open=independently_submitted, annotator_id=annotator_id,
                           auto_report_availability={"status": "included" if available_auto else
                               "withheld_until_independent_human_submission" if identity_compatible_auto_count else "no_identity_compatible_saved_report",
                               "included_count": len(available_auto), "identity_compatible_count": identity_compatible_auto_count,
                               "withheld_count": identity_compatible_auto_count if not independently_submitted else 0,
                               "excluded_identity_mismatches": incompatible_auto})}}
    bundle["manifest"]["audit_artifact_manifest_hash"] = digest(bundle["case"]["experiment_audit"]["artifact_manifest"])
    bundle["manifest"]["audit_identity_hash"] = digest(bundle["case"]["experiment_audit"]["identity"])
    bundle["manifest"]["experiment_audit_hash"] = digest(bundle["case"]["experiment_audit"])
    return bundle


@evaluator.get("/graded/workspace/bundles")
def p04_workspace_export_all_bundles(annotator_id: str, run_ids: list[str] | None = Query(default=None)):
    if run_ids is not None:
        if len(run_ids) != 3 or len(set(run_ids)) != 3:
            raise HTTPException(422, detail={"code": "SELECTED_EXPERIMENT_REQUIRES_THREE_DISTINCT_RUNS"})
        selected = []
        for run_id in run_ids:
            try: selected.append(get_json("runs_v2", run_id))
            except HTTPException as exc:
                if exc.status_code == 404: raise HTTPException(404, detail={"code": "SELECTED_EXPERIMENT_RUN_NOT_FOUND", "run_id": run_id}) from None
                raise
        methods = {x.get("method") for x in selected}
        identity_rows = {(x.get("scenario_id"), x.get("question_id"), x.get("snapshot_id"),
                          x.get("source_snapshot_hash"), x.get("provider"), x.get("model")) for x in selected}
        if methods != {"B1", "B2", "B3"} or len(identity_rows) != 1:
            raise HTTPException(409, detail={"code": "SELECTED_EXPERIMENT_CASE_IDENTITIES_NOT_COHERENT"})
        common = selected[0]
        snapshot = load_snapshot(common["snapshot_id"])
        if any(x.get("source_snapshot_hash") != snapshot.get("provenance", {}).get("snapshot_hash") for x in selected):
            raise HTTPException(409, detail={"code": "SELECTED_EXPERIMENT_SNAPSHOT_HASH_MISMATCH"})
        ref = _case_reference_state(common, snapshot)[0]
        if not ref or ref.get("reference_status") != "FROZEN" or ref.get("split") != "DEV":
            raise HTTPException(409, detail={"code": "SELECTED_EXPERIMENT_FROZEN_DEV_REFERENCE_REQUIRED"})
        cases = [p04_workspace_export_bundle(x["run_id"], annotator_id) for x in selected]
        if any(case["manifest"].get("reference_hash") != ref.get("reference_hash") for case in cases):
            raise HTTPException(409, detail={"code": "SELECTED_EXPERIMENT_REFERENCE_IDENTITY_NOT_COHERENT"})
        identity = {"scenario_id": common.get("scenario_id"), "question_id": common.get("question_id"),
                    "provider": common.get("provider"), "model": common.get("model"),
                    "snapshot_id": common.get("snapshot_id"), "snapshot_hash": snapshot.get("provenance", {}).get("snapshot_hash"),
                    "dataset_id": snapshot.get("identity", {}).get("dataset_id"),
                    "dataset_hash": snapshot.get("identity", {}).get("dataset_hash"),
                    "reference_version": ref.get("reference_version"), "reference_hash": ref.get("reference_hash")}
        package = {"bundle_type": "p04-review-handoff-set", "bundle_version": 2,
            "contract_version": REVIEW_WORKSPACE_VERSION, "audit_schema_version": "p04-experiment-audit-v1",
            "manifest": {"experiment_identity": identity, "experiment_id": "p04exp_" + digest(identity)[:16],
                         "case_count": len(cases), "run_ids": [x["run_id"] for x in selected],
                         "baseline_by_run": {x["run_id"]: x["method"] for x in selected},
                         "case_output_hashes": {c["manifest"]["run_id"]: c["manifest"]["output_hash"] for c in cases},
                         "case_auto_evaluation_ids": {c["manifest"]["run_id"]: c["manifest"]["auto_evaluation_ids"] for c in cases},
                         "dataset_included": False, "offline_review_ready": True},
            "cases": cases}
        package["manifest"]["package_hash"] = digest(cases)
        return package
    bundles = []
    for run in sorted(list_json("runs_v2"), key=lambda item: item.get("created_at", "")):
        if run.get("method") not in ("B1", "B2", "B3"):
            continue
        try:
            matching_run, ref = _run_reference(run["run_id"])
        except HTTPException:
            continue
        if ref and ref.get("split") == "DEV" and ref.get("reference_status") == "FROZEN":
            bundles.append(p04_workspace_export_bundle(matching_run["run_id"], annotator_id))
    return {"bundle_type": "p04-review-handoff-set", "bundle_version": 1,
            "contract_version": REVIEW_WORKSPACE_VERSION, "manifest": {"case_count": len(bundles), "dataset_included": False, "offline_review_ready": True}, "cases": bundles}


@evaluator.post("/graded/workspace/bundles/import")
def p04_workspace_import_bundle(bundle: dict):
    validate_storage_access()
    if bundle.get("bundle_type") == "p04-review-handoff-set" and bundle.get("bundle_version") in (1, 2):
        rows = bundle.get("cases")
        if not isinstance(rows, list): raise HTTPException(422, detail={"code": "INVALID_REVIEW_BUNDLE_SET"})
        if bundle.get("bundle_version") == 2:
            manifest = bundle.get("manifest", {})
            if len(rows) != 3 or manifest.get("case_count") != 3 or manifest.get("package_hash") != digest(rows):
                raise HTTPException(409, detail={"code": "SELECTED_EXPERIMENT_PACKAGE_HASH_MISMATCH"})
            identity = manifest.get("experiment_identity", {})
            case_runs = [row.get("case", {}).get("run", {}) for row in rows]
            case_refs = [row.get("case", {}).get("frozen_reference", {}) for row in rows]
            if ({x.get("method") for x in case_runs} != {"B1", "B2", "B3"}
                    or len({(x.get("scenario_id"), x.get("question_id"), x.get("snapshot_id"),
                             x.get("source_snapshot_hash"), x.get("provider"), x.get("model")) for x in case_runs}) != 1
                    or any(x.get("scenario_id") != identity.get("scenario_id")
                           or x.get("question_id") != identity.get("question_id")
                           or x.get("provider") != identity.get("provider") or x.get("model") != identity.get("model")
                           or x.get("snapshot_id") != identity.get("snapshot_id") for x in case_runs)
                    or any(x.get("reference_hash") != identity.get("reference_hash")
                           or x.get("reference_version") != identity.get("reference_version") for x in case_refs)):
                raise HTTPException(409, detail={"code": "SELECTED_EXPERIMENT_IDENTITY_MISMATCH"})
        results = [p04_workspace_import_bundle(row) for row in rows]
        return {"contract_version": REVIEW_WORKSPACE_VERSION, "imported": True, "case_count": len(results), "cases": results,
                "withheld_auto_cache_records": sum(x.get("withheld_auto_cache_records", 0) for x in results),
                "withheld_provider_diagnostics": sum(x.get("withheld_provider_diagnostics", 0) for x in results),
                "dataset_included": False, "offline_review_ready": True}
    if bundle.get("bundle_type") != "p04-review-handoff" or bundle.get("bundle_version") not in (1, 2):
        raise HTTPException(422, detail={"code": "UNSUPPORTED_REVIEW_BUNDLE"})
    case, manifest = bundle.get("case"), bundle.get("manifest")
    if not isinstance(case, dict) or not isinstance(manifest, dict): raise HTTPException(422, detail={"code": "INVALID_REVIEW_BUNDLE"})
    run, snapshot, ref = case.get("run"), case.get("snapshot"), case.get("frozen_reference")
    if not all(isinstance(x, dict) for x in (run, snapshot, ref)):
        raise HTTPException(422, detail={"code": "BUNDLE_MISSING_OFFLINE_REVIEW_INPUTS"})
    output_hash = digest(run.get("summary") or "")
    snapshot_copy = json.loads(json.dumps(snapshot))
    stored_snapshot_hash = snapshot_copy.get("provenance", {}).pop("snapshot_hash", None)
    if (output_hash != manifest.get("output_hash") or stored_snapshot_hash != manifest.get("snapshot_hash")
            or digest(snapshot_copy) != stored_snapshot_hash):
        raise HTTPException(409, detail={"code": "BUNDLE_OUTPUT_OR_SNAPSHOT_HASH_MISMATCH"})
    ref_copy = {k: v for k, v in ref.items() if k not in ("reference_hash", "storage_id", "created_at")}
    if (ref.get("snapshot_id") != snapshot.get("identity", {}).get("snapshot_id")
            or ref.get("reference_version") != manifest.get("reference_version")
            or ref.get("reference_hash") != manifest.get("reference_hash")
            or digest(ref_copy) != ref.get("reference_hash")):
        raise HTTPException(409, detail={"code": "BUNDLE_REFERENCE_IDENTITY_MISMATCH"})
    if (manifest.get("reference_provenance_hash", digest(ref.get("provenance", {}))) != digest(ref.get("provenance", {}))
            or manifest.get("reference_adoption_status", ref.get("provenance", {}).get("reference_adoption", {}).get("status"))
            != ref.get("provenance", {}).get("reference_adoption", {}).get("status")
            or manifest.get("evidence_hash", digest(case.get("evidence", []))) != digest(case.get("evidence", []))):
        raise HTTPException(409, detail={"code": "BUNDLE_REFERENCE_PROVENANCE_OR_EVIDENCE_MISMATCH"})
    if run.get("snapshot_id") != snapshot.get("identity", {}).get("snapshot_id"):
        raise HTTPException(409, detail={"code": "BUNDLE_RUN_SNAPSHOT_MISMATCH"})
    if bundle.get("bundle_version") == 2:
        audit = case.get("experiment_audit")
        if not isinstance(audit, dict) or audit.get("schema_version") != "p04-experiment-audit-v1":
            raise HTTPException(422, detail={"code": "BUNDLE_EXPERIMENT_AUDIT_MISSING"})
        audit_identity = audit.get("identity", {})
        expected_audit_identity = {"case_id": run.get("scenario_id"), "baseline": run.get("method"),
            "run_id": run.get("run_id"), "provider": run.get("provider"), "model": run.get("model"),
            "dataset_id": snapshot.get("identity", {}).get("dataset_id"),
            "dataset_hash": snapshot.get("identity", {}).get("dataset_hash"),
            "snapshot_id": run.get("snapshot_id"), "snapshot_hash": stored_snapshot_hash,
            "output_hash": output_hash, "reference_version": ref.get("reference_version"),
            "reference_hash": ref.get("reference_hash")}
        if audit_identity != expected_audit_identity:
            raise HTTPException(409, detail={"code": "BUNDLE_AUDIT_IDENTITY_MISMATCH"})
        manifest_rows = audit.get("artifact_manifest")
        if not isinstance(manifest_rows, list):
            raise HTTPException(422, detail={"code": "BUNDLE_AUDIT_ARTIFACT_MANIFEST_MISSING"})
        available_artifacts = {"case.run.summary": run.get("summary"), "case.snapshot": snapshot,
                               "case.frozen_reference": ref, "case.evidence": case.get("evidence")}
        generation_audit = audit.get("generation")
        available_artifacts["case.generation_trace"] = generation_audit
        available_artifacts.update({f"case.auto_reports/{x.get('evaluation_id')}": x for x in case.get("auto_reports", [])})
        available_artifacts.update({f"case.human_annotations/{x.get('annotation_id')}": x for x in case.get("human_annotations", [])})
        available_artifacts.update({f"case.hrr_records/{x.get('hrr_id')}": x for x in case.get("hrr_records", [])})
        available_artifacts.update({f"case.auto_eval_cache/{x.get('storage_id')}": x
                                    for x in audit.get("auto_stage_cache_records", [])})
        available_artifacts.update({f"case.provider_diagnostics/{x.get('diagnostic_id')}": x
                                    for x in audit.get("provider_diagnostics", [])})
        if (manifest.get("audit_artifact_manifest_hash") != digest(manifest_rows)
                or manifest.get("audit_identity_hash") != digest(audit_identity)
                or manifest.get("experiment_audit_hash") != digest(audit)):
            raise HTTPException(409, detail={"code": "BUNDLE_AUDIT_MANIFEST_HASH_MISMATCH"})
        for item in manifest_rows:
            if not isinstance(item, dict) or item.get("path") not in available_artifacts:
                raise HTTPException(422, detail={"code": "BUNDLE_AUDIT_ARTIFACT_PATH_INVALID"})
            if digest(available_artifacts[item["path"]]) != item.get("sha256"):
                raise HTTPException(409, detail={"code": "BUNDLE_AUDIT_ARTIFACT_HASH_MISMATCH", "path": item["path"]})
        expected_paths = set(available_artifacts)
        if {item.get("path") for item in manifest_rows} != expected_paths:
            raise HTTPException(409, detail={"code": "BUNDLE_AUDIT_ARTIFACT_SET_MISMATCH"})
    _immutable_store("snapshots_v2", snapshot["identity"]["snapshot_id"], snapshot)
    _immutable_store("runs_v2", run["run_id"], run)
    reference_id = "gradedref_" + digest({"snapshot_id": ref["snapshot_id"], "reference_version": ref["reference_version"]})[:16]
    imported_ref = {**ref, "storage_id": reference_id}
    source_reference = case.get("source_reference")
    if source_reference:
        source_link = ref.get("provenance", {}).get("reference_adoption", {}).get("source_reference", {})
        source_copy = {k: v for k, v in source_reference.items() if k not in ("reference_hash", "storage_id", "created_at")}
        if (source_reference.get("snapshot_id") != source_link.get("snapshot_id")
                or source_reference.get("reference_version") != source_link.get("reference_version")
                or source_reference.get("reference_hash") != source_link.get("reference_hash")
                or digest(source_copy) != source_reference.get("reference_hash")):
            raise HTTPException(409, detail={"code": "BUNDLE_SOURCE_REFERENCE_IDENTITY_MISMATCH"})
        source_id = source_reference.get("storage_id") or ("gradedref_" + digest({"snapshot_id": source_reference["snapshot_id"], "reference_version": source_reference["reference_version"]})[:16])
        _immutable_store("graded_references_v2", source_id, {**source_reference, "storage_id": source_id})
    _immutable_store("graded_references_v2", reference_id, imported_ref)
    bundle_annotator = manifest.get("annotator_id")
    submitted_for_bundle = any(a.get("annotator_id") == bundle_annotator
                               and a.get("run_id") == run["run_id"] and a.get("output_hash") == output_hash
                               and a.get("reference_hash") == ref.get("reference_hash")
                               and a.get("annotation_status") == "complete" and a.get("annotation_mode") == "strict"
                               and a.get("submitted_at") for a in case.get("human_annotations", []))
    for auto in case.get("auto_reports", []):
        if auto.get("run_id") != run["run_id"]:
            raise HTTPException(409, detail={"code": "BUNDLE_AUTO_IDENTITY_MISMATCH"})
        if (not submitted_for_bundle or auto.get("source_identity", {}).get("output_hash") != output_hash
                or auto.get("reference_identity", {}).get("reference_hash") != ref["reference_hash"]):
            raise HTTPException(409, detail={"code": "BUNDLE_AUTO_HIDDEN_UNTIL_INDEPENDENT_SUBMISSION"})
        if not auto.get("auto_evaluation_version"):
            _immutable_store("auto_report_provenance_v2", auto["evaluation_id"], auto)
            continue
        if auto.get("reference_identity", {}).get("reference_hash") != ref["reference_hash"]:
            raise HTTPException(409, detail={"code": "BUNDLE_AUTO_IDENTITY_MISMATCH"})
        _immutable_store("auto_evaluations_v2", auto["evaluation_id"], auto)
    withheld_auto_cache_records = 0
    withheld_provider_diagnostics = 0
    if bundle.get("bundle_version") == 2:
        for cache in case.get("experiment_audit", {}).get("auto_stage_cache_records", []):
            if cache.get("export_gate", {}).get("status") == "withheld":
                withheld_auto_cache_records += 1
                continue
            cache_record = cache.get("record")
            if not isinstance(cache_record, dict) or cache_record.get("run_id") != run.get("run_id"):
                raise HTTPException(409, detail={"code": "BUNDLE_CACHE_RUN_IDENTITY_MISMATCH"})
            cache_id = cache.get("storage_id")
            if not isinstance(cache_id, str):
                raise HTTPException(422, detail={"code": "BUNDLE_CACHE_ID_MISSING"})
            _immutable_store("auto_eval_cache_v2", cache_id, cache_record)
        for diagnostic in case.get("experiment_audit", {}).get("provider_diagnostics", []):
            if diagnostic.get("export_gate", {}).get("status") == "withheld":
                withheld_provider_diagnostics += 1
                continue
            diagnostic_id = diagnostic.get("diagnostic_id")
            if not isinstance(diagnostic_id, str):
                raise HTTPException(422, detail={"code": "BUNDLE_DIAGNOSTIC_ID_MISSING"})
            _immutable_store("provider_diagnostics", diagnostic_id, diagnostic)
    for annotation in case.get("human_annotations", []):
        if (annotation.get("run_id") != run["run_id"] or annotation.get("reference_hash") != ref["reference_hash"]
                or annotation.get("output_hash") != output_hash or annotation.get("annotator_id") != bundle_annotator):
            raise HTTPException(409, detail={"code": "BUNDLE_ANNOTATION_IDENTITY_MISMATCH"})
        _immutable_store("graded_annotations_v2", annotation["annotation_id"], annotation)
    for draft in case.get("drafts", []):
        if (draft.get("run_id") != run["run_id"] or draft.get("output_hash") != output_hash
                or draft.get("reference_hash") != ref["reference_hash"] or draft.get("annotator_id") != bundle_annotator):
            raise HTTPException(409, detail={"code": "BUNDLE_DRAFT_IDENTITY_MISMATCH"})
        _immutable_store("graded_drafts_v2", draft["draft_id"], draft)
    for hrr in case.get("hrr_records", []):
        if (hrr.get("run_id") != run["run_id"] or hrr.get("source_output_hash") != output_hash
                or hrr.get("annotator_id") != bundle_annotator):
            raise HTTPException(409, detail={"code": "BUNDLE_HRR_IDENTITY_MISMATCH"})
        _immutable_store("p04_hrr_v2", hrr["hrr_id"], hrr)
    return {"contract_version": REVIEW_WORKSPACE_VERSION, "imported": True, "run_id": run["run_id"],
            "case_id": run.get("scenario_id"), "dataset_included": False,
            "dataset_required_for": ["regeneration", "recomputing frozen analytical views from source data"],
            "offline_review_ready": True, "withheld_auto_cache_records": withheld_auto_cache_records,
            "withheld_provider_diagnostics": withheld_provider_diagnostics}


@evaluator.get("/graded/workspace/exports/annotations")
def p04_workspace_export_annotations(annotator_id: str | None = None):
    rows = [a for a in list_json("graded_annotations_v2") if a.get("workspace_contract_version") == REVIEW_WORKSPACE_VERSION
            and (annotator_id is None or a.get("annotator_id") == annotator_id)]
    notes = [{"run_id": x.get("run_id"), "annotator_id": x.get("annotator_id"), "annotation_id": x.get("annotation_id"),
              "revision": x.get("revision"), "run_note": x.get("notes", {}).get("run", ""),
              "claim_notes": {c.get("claim_id"): c.get("notes", "") for c in x.get("claims", []) + x.get("excluded_claims", [])},
              "ef_notes": {fid: ef.get("notes", "") for fid, ef in x.get("ef_assessments", {}).items()}}
             for x in rows]
    return {"contract_version": REVIEW_WORKSPACE_VERSION, "protocol_version": "P04-graded-v2", "annotations": rows, "notes": notes}


@evaluator.get("/graded/workspace/exports/scores")
def p04_workspace_export_scores(annotator_id: str | None = None):
    rows = [a for a in list_json("graded_annotations_v2") if a.get("workspace_contract_version") == REVIEW_WORKSPACE_VERSION
            and (annotator_id is None or a.get("annotator_id") == annotator_id)]
    return {"contract_version": REVIEW_WORKSPACE_VERSION, "scoring_version": SCORER_VERSION,
            "scores": [{"case_id": a.get("case_id"), "run_id": a.get("run_id"), "output_hash": a.get("output_hash"),
                        "snapshot_hash": a.get("snapshot_hash"), "reference_version": a.get("reference_version"),
                        "reference_hash": a.get("reference_hash"), "annotator_id": a.get("annotator_id"),
                        "annotation_id": a.get("annotation_id"), "revision": a.get("revision"),
                        "score": a.get("score"), "score_detail": a.get("score_detail")} for a in rows]}


@evaluator.get("/graded/workspace/exports/comparisons")
def p04_workspace_export_comparisons(annotator_id: str | None = None):
    exposures = [x for x in list_json("graded_auto_exposures_v2")
                 if annotator_id is None or x.get("annotator_id") == annotator_id]
    result, excluded = [], []
    seen = set()
    for exposure in exposures:
        key = (exposure.get("run_id"), exposure.get("annotator_id"))
        if key in seen: continue
        seen.add(key)
        try: result.append(p04_workspace_comparison(*key))
        except HTTPException as exc: excluded.append({"run_id": key[0], "annotator_id": key[1], "reason": exc.detail})
    return {"contract_version": REVIEW_WORKSPACE_VERSION, "comparisons": result,
            "valid_comparison_count": sum(x.get("valid_pair") is True for x in result),
            "excluded_or_unavailable": excluded, "excluded_count": len(excluded)}


@evaluator.post("/graded/auto-proposals")
def save_p04_auto_proposal(request: P04AutoProposal):
    run = get_json("runs_v2", request.run_id)
    ref = get_p04_reference(run["snapshot_id"], request.reference_version)
    auto_record = next((a for a in list_json("auto_evaluations_v2") if a.get("evaluation_id") == request.auto_evaluation_id), None)
    if not auto_record or auto_record.get("run_id") != request.run_id:
        raise HTTPException(422, detail={"code": "AUTO_EVALUATION_RUN_MISMATCH"})
    ref_ids = {f["fact_id"] for f in ref["expected_facts"]}
    if set(request.ef_proposals) - ref_ids:
        raise HTTPException(422, detail={"code": "UNKNOWN_PROPOSED_EF_ID"})
    auto_claim_ids = {c.get("claim_id") for c in auto_record.get("claims", []) if isinstance(c, dict)}
    if any(set(proposal.claim_ids) - auto_claim_ids for proposal in request.ef_proposals.values()):
        raise HTTPException(422, detail={"code": "UNKNOWN_AUTO_PROPOSED_CLAIM_ID"})
    ident = new_id("gradedauto")
    record = {"proposal_id": ident, **request.model_dump(mode="json"),
              "reference_hash": ref["reference_hash"], "created_at": datetime.now(timezone.utc).isoformat(),
              "scoring_status": "NOT_SCORED_AUTO_PROPOSALS_ONLY"}
    put_json("p04_auto_proposals_v2", ident, record)
    return record


@evaluator.get("/graded/auto-proposals/{proposal_id}")
def get_p04_auto_proposal(proposal_id: str):
    return get_json("p04_auto_proposals_v2", proposal_id)


@evaluator.post("/graded/auto-evaluate")
def p04_auto_evaluate(payload: dict, background_tasks: BackgroundTasks):
    """Queue one exact saved run; page reads and imports never dispatch evaluation."""
    run_id = payload.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise HTTPException(422, detail={"code": "SAVED_RUN_ID_REQUIRED"})
    if payload.get("offline", False):
        try:
            source_run = get_json("runs_v2", run_id)
            source_output_hash = digest(source_run.get("summary") or "")
            compatible_sources = [record for record in _unique_auto_reports(list_json("auto_evaluations_v2"))
                if record.get("run_id") == run_id
                and record.get("reference_version") == payload.get("reference_version")
                and record.get("source_identity", {}).get("output_hash") == source_output_hash
                and record.get("snapshot_id") == source_run.get("snapshot_id")
                and isinstance(record.get("raw_judgment_response"), str)
                and isinstance((record.get("evaluator_log") or {}).get("raw_response"), str)]
            saved = max(compatible_sources, key=lambda record: record.get("created_at", "")) if compatible_sources else None
            report = evaluate_saved_run(run_id, offline=True, reference_version=payload.get("reference_version"),
                                        mode=payload.get("mode", "strict"), execution_context=payload.get("execution_context"),
                                        _saved_judgment_response=saved.get("raw_judgment_response") if saved else None,
                                        _saved_judgment_log=saved.get("auto_judgment_log") if saved else None,
                                        _saved_extraction_response=(saved.get("evaluator_log") or {}).get("raw_response") if saved else None,
                                        _saved_extraction_log=saved.get("evaluator_log") if saved else None,
                                        _saved_source_report=saved)
            report["replay_provenance"] = {"source_evaluation_id": saved.get("evaluation_id") if saved else None,
                                           "mode": "saved_response_replay" if saved else "compatible_stage_cache_or_offline",
                                           "provider_calls": 0}
            put_json("auto_evaluations_v2", report["evaluation_id"], report)
            return {"evaluation_id": report.get("evaluation_id"), "run_id": run_id,
                    "status": report.get("execution_status"), "evaluation_context": report.get("evaluation_context"),
                    "data_eligibility": report.get("data_eligibility"), "provider_call_count": 0}
        except Exception as exc:
            raise HTTPException(422, detail={"code": "AUTO_EVALUATION_FAILED", "message": str(exc)}) from exc
    job = enqueue_auto(run_id, reference_version=payload.get("reference_version"),
                       mode=payload.get("mode", "strict"), run_task=None,
                       retry=payload.get("retry") is True)
    return {key: job.get(key) for key in ("job_id", "run_id", "snapshot_id", "output_hash", "reference_hash",
                                          "status", "blocked_reason", "evaluation_id", "provider_call_count")}


@evaluator.post("/graded/workspace/auto/start")
def p04_workspace_start_auto(payload: dict):
    run_id = payload.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise HTTPException(422, detail={"code": "SAVED_RUN_ID_REQUIRED"})
    # Daemon-thread schedule (run_task=None) keeps this POST under the tunnel budget.
    return enqueue_auto(run_id, reference_version=payload.get("reference_version"),
                        mode=payload.get("mode", "strict"), run_task=None,
                        retry=payload.get("retry") is True)


@evaluator.get("/graded/workspace/auto/jobs/{job_id}")
def p04_workspace_auto_job(job_id: str):
    return get_json("auto_evaluation_jobs_v2", job_id)


@evaluator.post("/graded/auto-evaluate/batch")
def p04_auto_evaluate_batch(payload: dict):
    run_ids = payload.get("run_ids")
    if not isinstance(run_ids, list) or not run_ids or any(not isinstance(x, str) or not x for x in run_ids):
        raise HTTPException(422, detail={"code": "AUTO_BATCH_INVALID", "message": "batch run_ids must be a non-empty list of saved run IDs"})
    results = []
    for run_id in run_ids:
        job = enqueue_auto(run_id, reference_version=payload.get("reference_version"), mode=payload.get("mode", "strict"))
        results.append({key: job.get(key) for key in ("job_id", "run_id", "status", "blocked_reason", "evaluation_id")})
    return {"batch_version": "auto-evaluation-batch-v1", "results": results}


@evaluator.get("/graded/auto-evaluations/{evaluation_id}")
def get_p04_auto_evaluation(evaluation_id: str, annotator_id: str):
    record = get_json("auto_evaluations_v2", evaluation_id)
    if not _auto_has_independent_submission(record, annotator_id):
        raise HTTPException(404, detail={"code": "AUTO_HIDDEN_UNTIL_INDEPENDENT_SUBMISSION"})
    return record


@evaluator.get("/graded/auto-evaluations")
def export_p04_auto_evaluations(annotator_id: str, format: str = "json"):
    records = [x for x in _unique_auto_reports(list_json("auto_evaluations_v2")) if x.get("auto_evaluation_version") == AUTO_REPORT_VERSION
               and _auto_has_independent_submission(x, annotator_id)]
    if format == "json":
        return {"protocol_version": "P04-graded-v2", "assessment_source": "auto", "evaluations": records}
    if format != "csv":
        raise HTTPException(422, detail={"code": "INVALID_EXPORT_FORMAT"})
    output = io.StringIO(); writer = csv.writer(output)
    writer.writerow(["evaluation_id", "run_id", "scenario_id", "dataset_id", "dataset_hash", "snapshot_id",
                     "reference_version", "reference_hash", "execution_status", "human_validation_status",
                     "metric", "numerator", "denominator", "value", "status"])
    for record in records:
        for metric, result in record.get("score", {}).get("metrics", {}).items():
            writer.writerow([record.get("evaluation_id"), record.get("run_id"),
                             record.get("source_identity", {}).get("scenario_id"),
                             record.get("source_identity", {}).get("dataset_id"), record.get("source_identity", {}).get("dataset_hash"),
                             record.get("snapshot_id"), record.get("reference_version"),
                             record.get("reference_identity", {}).get("reference_hash"), record.get("execution_status"),
                             record.get("human_validation_status"), metric, result.get("numerator"),
                             result.get("denominator"), result.get("value"), result.get("status")])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=p04-auto-evaluations.csv"})


@evaluator.get("/graded/auto-reports/summary")
def p04_auto_report_summary(format: str = "json"):
    history = _unique_auto_reports(list_json("auto_evaluations_v2"))
    retrospective = [x for x in history if x.get("data_eligibility") == "RETROSPECTIVE_DEV_ONLY"
                     or x.get("status") == "RETROSPECTIVE_DEV_ONLY"]
    records = [x for x in history if x.get("auto_evaluation_version") == AUTO_REPORT_VERSION
               and x.get("data_eligibility") != "RETROSPECTIVE_DEV_ONLY"
               and x.get("status") != "RETROSPECTIVE_DEV_ONLY" and _auto_has_independent_submission(x)]
    replays = [x for x in records if x.get("cache_provenance", {}).get("replay_mode")]
    records = [x for x in records if not x.get("cache_provenance", {}).get("replay_mode")]
    legacy_count = sum(x.get("protocol_version") == "P04-graded-v2" and x not in records and x not in replays
                       and x not in retrospective for x in history)
    cohorts = {}
    for row in records:
        identity = row.get("source_identity", {})
        generation = row.get("generation_identity") or {}
        evaluator = row.get("evaluator_identity") or {}
        key = (row.get("protocol_version"), row.get("reference_version"), row.get("reference_identity", {}).get("reference_hash"),
               identity.get("dataset_id"), identity.get("dataset_hash"), identity.get("scenario_id"),
               row.get("annotation_mode"), generation.get("method"), generation.get("provider"), generation.get("model"),
               generation.get("config_hash"), generation.get("method_version"), generation.get("prompt_version"),
               evaluator.get("extraction_provider"), evaluator.get("extraction_model"), evaluator.get("extraction_config_hash"),
               evaluator.get("judgment_provider"), evaluator.get("judgment_model"), evaluator.get("judgment_config_hash"),
               row.get("evaluator_versions", {}).get("ef_judgment"), row.get("evaluator_versions", {}).get("judgment_prompt"))
        cohorts.setdefault(key, {}).setdefault(row.get("run_id"), []).append(row)
    rows = []
    for key, by_run in cohorts.items():
        selected = [max(items, key=lambda x: (x.get("created_at", ""), x.get("evaluation_id", "")))
                    for items in by_run.values()]
        historical_count = sum(len(items) - 1 for items in by_run.values())
        metrics = {}
        for name in ("GC", "IWC", "SCP", "UCR", "CR", "NC", "QR", "SF", "ECR", "EPR", "QC", "Clarity", "HRR"):
            values, states = [], {}
            for record in selected:
                result = record.get("score", {}).get("metrics", {}).get(name, {})
                state = result.get("status", "pending")
                if record.get("score", {}).get("annotation_status") != "complete" and state == "complete":
                    state = "incomplete"
                states[state] = states.get(state, 0) + 1
                if (record.get("score", {}).get("annotation_status") == "complete" and state == "complete" and
                        isinstance(result.get("value"), (int, float)) and not isinstance(result.get("value"), bool)):
                    values.append(result["value"])
            metrics[name] = {"auto_mean": sum(values) / len(values) if values else None,
                             "n_auto_valid": len(values), "n_incomplete": states.get("incomplete", 0),
                             "n_pending": states.get("pending", 0), "status_counts": states}
        rows.append({"protocol_version": key[0], "assessment_source": "auto", "reference_version": key[1],
                     "reference_hash": key[2], "dataset_id": key[3], "dataset_hash": key[4], "scenario_id": key[5],
                     "annotation_mode": key[6], "method": key[7], "generation_provider": key[8], "generation_model": key[9],
                     "generation_config_hash": key[10], "method_version": key[11], "generation_prompt_version": key[12],
                     "extraction_provider": key[13], "extraction_model": key[14], "extraction_config_hash": key[15],
                     "evaluator_provider": key[16], "evaluator_model": key[17], "evaluator_config_hash": key[18],
                     "evaluator_version": key[19], "prompt_version": key[20],
                     "run_count": len(selected), "selected_evaluation_count": len(selected), "historical_evaluation_count": historical_count,
                     "incomplete_profile_count": sum(r.get("score", {}).get("annotation_status") != "complete" for r in selected),
                     "failed_evaluation_count": sum(r.get("execution_status") == "failed" for r in selected),
                     "partial_evaluation_count": sum(r.get("execution_status") == "partial" for r in selected),
                     "execution_status_counts": {s: sum(r.get("execution_status") == s for r in selected) for s in ("completed", "partial", "failed")},
                     "human_validation_status": "NOT_VALIDATED_AGAINST_HUMANS", "metrics": metrics})
    report = {"aggregation": "Latest non-replay evaluation per run within exact generation/evaluator/reference/data/mode cohort; only complete profiles enter primary means",
              "selection_policy": "latest created_at, then evaluation_id; replay reports are historical diagnostics, not new generated outputs",
              "historical_incompatible_report_count": legacy_count, "replay_report_count_excluded": len(replays),
              "retrospective_dev_only_report_count_excluded": len(retrospective), "by_scenario": rows}
    if format == "json": return report
    if format != "csv": raise HTTPException(422, detail={"code": "INVALID_EXPORT_FORMAT"})
    output = io.StringIO(); writer = csv.writer(output)
    writer.writerow(["scenario_id", "reference_version", "reference_hash", "dataset_hash", "evaluator_version",
                     "prompt_version", "metric", "auto_mean", "n_auto_valid", "status_counts"])
    for row in rows:
        for metric, result in row["metrics"].items():
            writer.writerow([row["scenario_id"], row["reference_version"], row["reference_hash"], row["dataset_hash"],
                             row["evaluator_version"], row["prompt_version"], metric, result["auto_mean"],
                             result["n_auto_valid"], json.dumps(result["status_counts"], sort_keys=True)])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=p04-auto-summary.csv"})


@evaluator.get("/graded/annotations/{annotation_id}")
def get_p04_annotation(annotation_id: str):
    return get_json("graded_annotations_v2", annotation_id)


@evaluator.get("/graded/annotations")
def export_p04_annotations(format: str = "json"):
    records = [a for a in list_json("graded_annotations_v2") if a.get("protocol_version") == "P04-graded-v2" and a.get("annotation_id")]
    if format == "json":
        return {"protocol_version": "P04-graded-v2", "annotations": records}
    if format != "csv":
        raise HTTPException(422, detail={"code": "INVALID_EXPORT_FORMAT"})
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["annotation_id", "run_id", "scenario_id", "method", "annotator_id", "annotation_mode",
                     "annotation_status", "protocol_version", "reference_version", "reference_hash", "dataset_hash",
                     "generation_config_hash", "metric", "numerator", "denominator", "value", "status"])
    for row in records:
        for metric, result in row.get("score", {}).get("metrics", {}).items():
            writer.writerow([row.get("annotation_id"), row.get("run_id"), row.get("scenario_id"), row.get("method"),
                             row.get("annotator_id"), row.get("annotation_mode"), row.get("annotation_status"),
                             row.get("protocol_version"), row.get("reference_version"), row.get("reference_hash"),
                             row.get("dataset_hash"), row.get("generation_config_hash"), metric, result.get("numerator"), result.get("denominator"),
                             result.get("value"), result.get("status")])
    output.seek(0)
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=p04-graded-v2-annotations.csv"})


@evaluator.get("/graded/reports/summary")
def p04_evaluation_report(split: str = "DEV", format: str = "json"):
    if split not in ("DEV", "HELD-OUT"):
        raise HTTPException(422, detail={"code": "INVALID_SPLIT"})
    references = {r.get("snapshot_id"): r for r in list_json("graded_references_v2")
                  if r.get("split") == split and r.get("protocol_version") == "P04-graded-v2"}
    runs = []
    for run in list_json("runs_v2"):
        ref = references.get(run.get("snapshot_id"))
        if ref:
            runs.append((run, ref))
    eligible_run_ids = {r.get("run_id") for r, _ in runs}
    annotations = [a for a in list_json("graded_annotations_v2") if a.get("protocol_version") == "P04-graded-v2"
                   and a.get("annotation_id") and a.get("run_id") in eligible_run_ids]
    # Retain latest version per annotator/run/mode, then average annotators
    # within run and runs within scenario. Protocol, reference and data cohorts
    # stay separate throughout.
    latest = {}
    for ann in sorted(annotations, key=lambda x: x.get("created_at", "")):
        latest[(ann.get("run_id"), ann.get("annotator_id"), ann.get("annotation_mode"))] = ann
    cohort_rows = {}
    metric_names = ("GC", "IWC", "SCP", "UCR", "CR", "NC", "QR", "SF", "ECR", "EPR", "QC", "Clarity", "HRR")
    for ann in latest.values():
        key = (ann.get("protocol_version"), ann.get("reference_version"), ann.get("reference_hash"),
               ann.get("dataset_hash"), ann.get("generation_config_hash"), ann.get("method"), ann.get("scenario_id"), ann.get("annotation_mode"))
        cohort_rows.setdefault(key, []).append(ann)
    annotated_run_ids = {a.get("run_id") for a in latest.values()}
    for run, ref in runs:
        if run.get("run_id") in annotated_run_ids:
            continue
        config_hash = digest({"manifest": run.get("method_manifest"), "config": run.get("config") or run.get("generation_config")})
        key = (ref.get("protocol_version"), ref.get("reference_version"), ref.get("reference_hash"),
               ref.get("dataset_hash"), config_hash, run.get("method"), run.get("scenario_id"), "unannotated")
        cohort_rows.setdefault(key, [])

    def mean(values):
        valid = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
        return sum(valid) / len(valid) if valid else None

    rows = []
    for key, anns in cohort_rows.items():
        per_run = {}
        for ann in anns:
            per_run.setdefault(ann["run_id"], []).append(ann)
        metric_output = {}
        for metric in metric_names:
            run_values = []
            valid_n = na_n = incomplete_n = pending_n = unassessable_n = 0
            fractions = []
            for same_run in per_run.values():
                vals = []
                for ann in same_run:
                    result = ann.get("score", {}).get("metrics", {}).get(metric, {})
                    state, value = result.get("status"), result.get("value")
                    profile_complete = ann.get("annotation_status") == "complete" and ann.get("score", {}).get("annotation_status") == "complete"
                    if state:
                        fractions.append({"annotation_id": ann.get("annotation_id"),
                                          "numerator": result.get("numerator"),
                                          "denominator": result.get("denominator"), "status": state})
                    if state == "complete" and value is not None and profile_complete:
                        vals.append(value); valid_n += 1
                    elif state == "not_applicable":
                        na_n += 1
                    elif state == "unassessable":
                        unassessable_n += 1
                    elif state == "incomplete" or (state == "complete" and not profile_complete):
                        incomplete_n += 1
                    elif state == "pending" or not state:
                        pending_n += 1
                run_values.append(mean(vals))
            metric_output[metric] = {"value": mean(run_values), "n_valid": valid_n, "n_na": na_n,
                                     "n_incomplete": incomplete_n, "n_pending": pending_n, "n_unassessable": unassessable_n,
                                     "n_incomplete_profile": sum(a.get("annotation_status") != "complete" or
                                                                   a.get("score", {}).get("annotation_status") != "complete"
                                                                   for same_run in per_run.values() for a in same_run),
                                     "annotation_fractions": fractions}
        run_ids = set(per_run)
        execution = [r for r, ref in runs if ref.get("reference_version") == key[1] and
                     ref.get("reference_hash") == key[2] and ref.get("dataset_hash") == key[3] and
                     digest({"manifest": r.get("method_manifest"), "config": r.get("config") or r.get("generation_config")}) == key[4] and
                     r.get("method") == key[5] and r.get("scenario_id") == key[6]]
        rows.append({"protocol_version": key[0], "reference_version": key[1], "reference_hash": key[2],
                     "dataset_hash": key[3], "generation_config_hash": key[4], "method": key[5], "scenario_id": key[6], "annotation_mode": key[7],
                     "run_count": len(per_run) if per_run else len(execution), "annotation_count": len(anns),
                     "unannotated_run_count": len(execution) if key[7] == "unannotated" else 0,
                     "incomplete_annotation_count": sum(a.get("annotation_status") != "complete" for a in anns),
                      "incomplete_score_profile_count": sum(a.get("score", {}).get("annotation_status") != "complete" for a in anns),
                     "failed_run_count": sum(r.get("status") == "failed" for r in execution),
                     "partial_run_count": sum(r.get("status") == "partial" for r in execution),
                     "completed_run_count": sum(r.get("status") == "completed" for r in execution),
                     "generation_completion_rate": (sum(r.get("status") == "completed" for r in execution) / len(execution)) if execution else None,
                     "empty_output_count": sum(r.get("status") != "failed" and not (r.get("summary") or "").strip() for r in execution),
                     "metrics": metric_output})
    rows.sort(key=lambda r: (r["protocol_version"], r["reference_version"], r["dataset_hash"], r["generation_config_hash"], r["method"], r["scenario_id"], r["annotation_mode"]))
    report = {"split": split, "aggregation": "latest annotator annotation -> annotator mean per run -> run mean per scenario; incomplete profiles excluded from primary means; incompatible protocol/reference/dataset/method/mode cohorts separate",
              "by_scenario": rows}
    if format == "json":
        return report
    if format != "csv":
        raise HTTPException(422, detail={"code": "INVALID_EXPORT_FORMAT"})
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["protocol_version", "reference_version", "reference_hash", "dataset_hash", "generation_config_hash", "method", "scenario_id", "annotation_mode", "run_count", "annotation_count", "unannotated_run_count", "failed_run_count", "partial_run_count", "completed_run_count", "generation_completion_rate", "empty_output_count", "metric", "value", "n_valid", "n_na", "n_unassessable", "n_incomplete", "n_pending", "annotation_fractions_json"])
    for row in rows:
        for metric, value in row["metrics"].items():
            writer.writerow([row["protocol_version"], row["reference_version"], row["reference_hash"], row["dataset_hash"], row["generation_config_hash"], row["method"], row["scenario_id"], row["annotation_mode"], row["run_count"], row["annotation_count"], row["unannotated_run_count"], row["failed_run_count"], row["partial_run_count"], row["completed_run_count"], row["generation_completion_rate"], row["empty_output_count"], metric, value["value"], value["n_valid"], value["n_na"], value["n_unassessable"], value["n_incomplete"], value["n_pending"], json.dumps(value["annotation_fractions"], ensure_ascii=False)])
    out.seek(0)
    return StreamingResponse(iter([out.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=p04-graded-v2-report.csv"})


@evaluator.get("/reports/summary")
def evaluation_report(split: str = "DEV", final_only: bool = False):
    if split not in ("DEV", "HELD-OUT"):
        raise HTTPException(422, detail={"code": "INVALID_SPLIT"})
    benches = [b for b in list_json("benchmarks_v2") if b["split"] == split and (not final_only or b["final_score_eligible"])]
    run_to_bench = {r["run_id"]: b for b in benches for r in b["runs"] if "run_id" in r}
    latest = {}
    for a in sorted(list_json("annotations_v2"), key=lambda x: x["created_at"]):
        if a["run_id"] in run_to_bench:
            latest[(a["run_id"], a["annotator_id"])] = a
    # Mean across annotators first, then repeated runs, then scenarios. This avoids
    # weighting scenarios by their number of runs/annotators. Never merge protocols.
    metrics = ["supported_claim_precision", "importance_weighted_coverage", "numerical_correctness",
               "qualification_coverage", "question_relevance", "scope_fidelity", "unsupported_claim_rate"]
    grouped = {}
    for (run_id, annotator_id), a in latest.items():
        run = get_json("runs_v2", run_id)
        bench = run_to_bench[run_id]
        snap = load_snapshot(run["snapshot_id"])
        manifest_hash = digest({"manifest": bench["method_manifest"], "config": bench["config"]})
        cohort = (a["reference_hash"], run_id)
        key = (bench["protocol"]["protocol_hash"] if bench["protocol"] else "pilot_not_frozen",
               manifest_hash, run["method"], snap["generation_scenario"]["question_type"], run["scenario_id"])
        grouped.setdefault(key, {}).setdefault(cohort, []).append(a["metrics"])
    rows = []
    def mean(values):
        valid = [v for v in values if v is not None]
        return sum(valid)/len(valid) if valid else None
    for key, runs in grouped.items():
        rows.append({"protocol_hash": key[0], "generation_cohort": key[1], "method": key[2], "question_type": key[3],
                     "scenario_id": key[4], "run_count": len(runs),
                     "metrics": {m: mean([mean([a[m] for a in annotations]) for annotations in runs.values()]) for m in metrics}})
    by_method = {}
    for row in rows:
        key = (row["protocol_hash"], row["generation_cohort"], row["method"], row["question_type"])
        by_method.setdefault(key, []).append(row)
    return {"split": split, "final_only": final_only, "aggregation": "annotator mean -> run mean -> scenario macro mean; nulls excluded",
            "by_scenario": rows,
            "by_method_and_question_type": [{"protocol_hash": k[0], "generation_cohort": k[1], "method": k[2], "question_type": k[3],
                                              "scenario_count": len(values), "metrics": {m: mean([v["metrics"][m] for v in values]) for m in metrics}}
                                             for k, values in by_method.items()]}


@evaluator.get("/{benchmark_run_id}")
def workspace(benchmark_run_id: str):
    bench = get_json("benchmarks_v2", benchmark_run_id)
    ref = reference_for(bench["snapshot_id"])
    if bench["reference_hash"] != ref["reference_hash"]:
        raise HTTPException(409, detail={"code": "REFERENCE_CHANGED"})
    run_ids = {r["run_id"] for r in bench["runs"] if "run_id" in r}
    annotations = sorted((a for a in list_json("annotations_v2") if a["run_id"] in run_ids), key=lambda x: x["created_at"])
    latest = {}
    for a in annotations:
        latest[(a["run_id"], a["annotator_id"])] = a
    return {"benchmark": bench, "evaluation_reference": ref,
            "supporting_analytical_evidence": load_snapshot(bench["snapshot_id"]),
            "runs": [get_json("runs_v2", rid) for rid in sorted(run_ids)],
            "annotations": list(latest.values()), "annotation_history": annotations,
            "metrics": {"status": "frozen_protocol" if bench["protocol"] and bench["protocol"]["freeze_status"] == "FROZEN" else "pilot_not_frozen",
                        "per_annotation": [{"run_id": a["run_id"], "annotator_id": a["annotator_id"], **a["metrics"]} for a in latest.values()]},
            "pilot_agreement": agreement(list(latest.values()))}


router.include_router(evaluator)
