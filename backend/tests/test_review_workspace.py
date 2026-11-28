"""Offline workspace lifecycle tests. All records are synthetic fixtures, never human labels."""
import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.storage import put_json, get_json
from app.v2.analytics import digest
from app.v2.auto_evaluation import AUTO_REPORT_VERSION
from app.v2.graded_evaluation import SCORER_VERSION
from app.v2 import auto_pilot


def _fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "isolated-review-fixtures"))
    monkeypatch.setenv("EVALUATOR_API_KEY", "fixture-key")
    monkeypatch.setenv("GENERATION_PROVIDER", "mock")
    snapshot = {
        "identity": {"snapshot_id": "snap_0000000000000001", "dataset_id": "fixture", "dataset_hash": "fixture-hash", "scenario_id": "S01", "question_id": "Q001", "schema_version": "2.0", "kpi_dictionary_version": "fixture", "preprocessing_version": "fixture"},
        "generation_scenario": {"question": "Fixture question", "scenario_id": "S01", "question_id": "Q001"},
        "frozen_scope": {"analysis_period": {"start": "2011-03-01", "end": "2011-03-31"}, "comparison_enabled": False, "comparison_period": None, "filters": {"country": None, "product": None}},
        "analytical_primitives": {}, "queryable_views": [{"view_ref": "VIEW01", "rows": [{"value": 1.0}]}], "data_quality": [], "provenance": {"source": "fixture"},
    }
    snapshot["provenance"]["snapshot_hash"] = digest(snapshot)
    put_json("snapshots_v2", snapshot["identity"]["snapshot_id"], snapshot)
    fact = {"fact_id": "EF01", "statement": "Required fixture fact", "weight": 1, "weight_reason": "fixture", "anchors": {"0": "Absent", "1": "Partial", "2": "Mostly", "3": "Complete"}, "allowed_grades": [0, 1, 2, 3], "evidence_refs": ["VIEW01"]}
    ref = {"protocol_version": "P04-graded-v2", "reference_version": "fixture-v1", "scenario_id": "S01", "snapshot_id": snapshot["identity"]["snapshot_id"], "dataset_hash": "fixture-hash", "question_id": "Q001", "citation_policy": "all_factual", "reference_status": "FROZEN", "split": "DEV", "provenance": {"source": "fixture"}, "expected_facts": [fact], "required_qualifications": []}
    ref["reference_hash"] = digest(ref)
    ref["storage_id"] = "gradedref_0000000000000001"
    put_json("graded_references_v2", ref["storage_id"], ref)
    summary = "Sales were £10. Stock increased by two."
    run = {"run_id": "run_0000000000000001", "snapshot_id": snapshot["identity"]["snapshot_id"], "source_snapshot_hash": snapshot["provenance"]["snapshot_hash"], "scenario_id": "S01", "question_id": "Q001", "method": "B1", "status": "completed", "summary": summary, "claims": [{"text": "Sales were £10.", "supporting_refs": ["VIEW01"]}], "provider": "fixture", "model": "fixture", "generation_input": {"view_ref": "VIEW01"}, "prompt": "fixture prompt", "created_at": "2026-01-01T00:00:00Z", "usage": None}
    put_json("runs_v2", run["run_id"], run)
    put_json("auto_evaluations_v2", "autoeval_0000000000000001", {
        "evaluation_id": "autoeval_0000000000000001", "auto_evaluation_version": AUTO_REPORT_VERSION,
        "run_id": run["run_id"], "snapshot_id": run["snapshot_id"], "execution_status": "partial", "reference_identity": {"reference_hash": ref["reference_hash"]},
        "annotation_mode": "strict", "source_identity": {"run_id": run["run_id"], "snapshot_id": run["snapshot_id"], "snapshot_hash": snapshot["provenance"]["snapshot_hash"], "output_hash": digest(run["summary"])},
        "auto_assessment": {"execution_status": "partial", "claims": [{"claim_id": "A1", "text": "Sales were Â£10.", "span": {"resolved": {"start": 0, "end": 15}}, "classification": "S"}],
                            "ef_assessments": {"EF01": {"grade": 0, "status": "complete", "reason": "fixture only"}}},
        "score": {"scorer_version": SCORER_VERSION, "metrics": {"GC": {"value": None, "numerator": 0, "denominator": 3, "status": "incomplete", "reason": "partial fixture report"}}},
        "created_at": "2026-01-01T00:00:00Z",
    })
    first_auto = get_json("auto_evaluations_v2", "autoeval_0000000000000001")
    first_auto["auto_assessment"].update(question_relevance=2, clarity=1)
    first_auto["auto_judgment_log"] = {"prompt_version": "fixture-auto-judgment-v1",
        "provider": "fixture-provider", "model": "fixture-model"}
    first_auto["score"]["metrics"].update({
        "QR": {"value": 2, "scale": "0-3", "status": "complete", "source": "human_annotation"},
        "Clarity": {"value": 1, "scale": "0-3", "status": "complete", "source": "human_annotation"},
        "HRR": {"value": None, "scale": "1-5", "status": "pending", "source": "human_annotation"}})
    put_json("auto_evaluations_v2", first_auto["evaluation_id"], first_auto)
    put_json("auto_evaluations_v2", "autoeval_0000000000000002", {
        "evaluation_id": "autoeval_0000000000000002", "auto_evaluation_version": AUTO_REPORT_VERSION,
        "run_id": run["run_id"], "snapshot_id": run["snapshot_id"], "execution_status": "partial", "reference_identity": {"reference_hash": ref["reference_hash"]},
        "annotation_mode": "strict", "source_identity": {"run_id": run["run_id"], "snapshot_id": run["snapshot_id"], "snapshot_hash": snapshot["provenance"]["snapshot_hash"], "output_hash": digest(run["summary"])},
        "auto_assessment": {}, "score": {"scorer_version": SCORER_VERSION, "metrics": {}},
        "cache_provenance": {"replay_mode": True}, "created_at": "2027-01-01T00:00:00Z",
    })
    # Use ASCII fixture content with source-derived offsets so exact-span
    # comparison tests validate the intended contract rather than mojibake.
    summary = "Sales were 10 GBP. Stock increased by two."
    first_claim = "Sales were 10 GBP."
    run.update(summary=summary, claims=[{"text": first_claim, "supporting_refs": ["VIEW01"]}])
    put_json("runs_v2", run["run_id"], run)
    auto = get_json("auto_evaluations_v2", "autoeval_0000000000000001")
    auto["source_identity"]["output_hash"] = digest(summary)
    auto["auto_assessment"]["claims"][0].update(text=first_claim, span={"resolved": {"start": 0, "end": len(first_claim)}})
    put_json("auto_evaluations_v2", auto["evaluation_id"], auto)
    replay = get_json("auto_evaluations_v2", "autoeval_0000000000000002")
    replay["source_identity"]["output_hash"] = digest(summary)
    put_json("auto_evaluations_v2", replay["evaluation_id"], replay)
    client = TestClient(importlib.import_module("app.main").app)
    headers = {"X-Evaluator-Key": "fixture-key"}
    return client, headers, ref, run, snapshot


def test_offline_independent_review_submit_compare_bundle_roundtrip(tmp_path, monkeypatch):
    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    path = f"/api/evaluations/graded/workspace/cases/{run['run_id']}?annotator_id=fixture-reviewer"
    raw_judgment = '{"ef_assessments":{"EF01":{"grade":3}},"marker":"AUTO_PRIVATE_JUDGMENT"}'
    cache_id = "autocache_00000000000000a1"
    cache_record = {"cache_key": "fixture-cache", "stage_version": "fixture-stage-v1", "prompt_version": "fixture-prompt-v1",
        "input_hash": "fixture-input", "reference_hash": ref["reference_hash"], "run_id": run["run_id"],
        "raw_response": raw_judgment, "evaluator_log": {"request_trace": {"prompt": "PRIVATE AUTO PROMPT",
            "request_audit": {"request_body": {"messages": [{"content": "PRIVATE NESTED AUTO REQUEST"}]},
                              "response": {"raw_response": raw_judgment}}}}, "created_at": "2026-01-01T00:00:00Z"}
    diagnostic_id = "diag_00000000000000a1"
    diagnostic_record = {"diagnostic_id": diagnostic_id, "related_run_id": run["run_id"],
        "raw_response": "PRIVATE AUTO DIAGNOSTIC", "details": {"auto_judgment": {"ef_assessments": {"EF01": {"grade": 3}}}}}
    put_json("auto_eval_cache_v2", cache_id, cache_record)
    put_json("provider_diagnostics", diagnostic_id, diagnostic_record)
    run["error_diagnostics"] = {"provider_diagnostic_id": diagnostic_id}
    put_json("runs_v2", run["run_id"], run)
    pre_submission_bundle_response = client.get(
        f"/api/evaluations/graded/workspace/bundles/{run['run_id']}?annotator_id=fixture-reviewer", headers=headers)
    assert pre_submission_bundle_response.status_code == 200
    pre_submission_bundle = pre_submission_bundle_response.json()
    pre_audit = pre_submission_bundle["case"]["experiment_audit"]
    assert pre_audit["auto_payload_export_gate"]["status"] == "withheld"
    assert pre_audit["auto_payload_export_gate"]["withheld_payload_count"] >= 4
    assert "AUTO_PRIVATE_JUDGMENT" not in pre_submission_bundle_response.text
    assert "PRIVATE AUTO DIAGNOSTIC" not in pre_submission_bundle_response.text
    assert "PRIVATE AUTO PROMPT" not in pre_submission_bundle_response.text
    redacted_cache = next(x for x in pre_audit["auto_stage_cache_records"] if x["storage_id"] == cache_id)
    assert redacted_cache["record"]["raw_response"] is None
    assert redacted_cache["export_gate"]["status"] == "withheld"
    redacted_diagnostic = next(x for x in pre_audit["provider_diagnostics"] if x["diagnostic_id"] == diagnostic_id)
    assert redacted_diagnostic["raw_response"] is None
    assert redacted_diagnostic["details"]["auto_judgment"] is None
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "withheld-bundle-import"))
    withheld_import = client.post("/api/evaluations/graded/workspace/bundles/import", headers={**headers, "Content-Type": "application/json"},
                                  content=pre_submission_bundle_response.content)
    assert withheld_import.status_code == 200, withheld_import.text
    assert withheld_import.json()["withheld_auto_cache_records"] == 1
    assert withheld_import.json()["withheld_provider_diagnostics"] == 1
    withheld_root = tmp_path / "withheld-bundle-import"
    assert not (withheld_root / "auto_eval_cache_v2" / f"{cache_id}.json").exists()
    assert not (withheld_root / "provider_diagnostics" / f"{diagnostic_id}.json").exists()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "isolated-review-fixtures"))
    before = client.get(path, headers=headers).json()
    assert before["reference"] is None and before["auto"] is None and before["generation_trace"] is None
    hrr = {"run_id": run["run_id"], "annotator_id": "fixture-reviewer", "rating": 4, "source_output_hash": digest(run["summary"]), "independent_rating": True}
    assert client.post("/api/evaluations/graded/hrr", headers=headers, json=hrr).status_code == 200
    unlocked = client.get(path, headers=headers).json()
    assert unlocked["reference"] and unlocked["auto"] is None
    draft = {"contract_version": "p04-human-review-workspace-v1", "run_id": run["run_id"], "annotator_id": "fixture-reviewer", "snapshot_hash": snapshot["provenance"]["snapshot_hash"], "output_hash": digest(run["summary"]), "reference_version": ref["reference_version"], "reference_hash": ref["reference_hash"], "annotation": {"claims": []}}
    assert client.put("/api/evaluations/graded/workspace/drafts", headers=headers, json=draft).status_code == 200
    assert client.get(f"/api/evaluations/graded/workspace/drafts/{run['run_id']}/fixture-reviewer", headers=headers).json()["draft"]
    claims = [
        {"claim_id": "H001", "text": "Sales were £10.", "start": 0, "end": 15, "classification": "S", "factual_status": "factual", "quantitative": True, "numerical_status": "correct", "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": [{"citation_id": "VIEW01", "supports_claim": True}], "citations": ["VIEW01"], "reason": "fixture", "notes": ""},
        {"claim_id": "H002", "text": "Stock increased by two.", "start": 16, "end": 39, "classification": "U", "factual_status": "factual", "quantitative": True, "numerical_status": "unverifiable", "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": [], "citations": [], "reason": "fixture missed claim", "notes": "Added independently; fixture only"},
    ]
    claims[0].update(text=run["summary"][:18], start=0, end=18)
    claims[1].update(text=run["summary"][19:42], start=19, end=42)
    ann = {"protocol_version": "P04-graded-v2", "workspace_contract_version": "p04-human-review-workspace-v1", "reference_version": ref["reference_version"], "run_id": run["run_id"], "annotator_id": "fixture-reviewer", "annotation_mode": "strict", "annotation_status": "complete", "segmentation_complete": True, "claim_processing_complete": True, "claims": claims, "excluded_claims": [], "ef_assessments": {"EF01": {"grade": 0, "claim_ids": [], "reason": "Fixture confirmed omission", "notes": "", "status": "complete", "provenance": {"source": "human"}, "supporting_spans": [], "unresolved_issues": [], "omission_confirmed": True}}, "qualification_assessments": {}, "question_relevance": 0, "clarity": 0, "concision": {"notes": ""}, "style_preference": {"notes": ""}, "repetition_notes": [], "annotation_provenance": {"source": "human", "independent_before_auto": True}, "unresolved_issues": [], "source_summary": run["summary"], "notes": {"run": "synthetic test fixture"}}
    assert client.post("/api/evaluations/graded/workspace/submit", headers=headers, json={**ann, "source_summary": "different output"}).status_code == 409
    assert client.post("/api/evaluations/graded/workspace/submit", headers=headers, json={**ann, "reference_version": "wrong-reference"}).status_code == 409
    unfinished_numeric_review = {**ann, "claims": [dict(claims[0], numerical_status="unassessed"), claims[1]]}
    unfinished_response = client.post("/api/evaluations/graded/workspace/submit", headers=headers, json=unfinished_numeric_review)
    assert unfinished_response.status_code == 422
    assert unfinished_response.json()["detail"]["code"] == "FACTUAL_NUMERIC_REVIEW_INCOMPLETE"
    # A fabricated citation identifier or mismatched attachment decision is rejected.
    bad = {**ann, "claims": [dict(claims[0], citation_checks=[{"citation_id": "NOT_ATTACHED", "supports_claim": True}]), claims[1]]}
    assert client.post("/api/evaluations/graded/workspace/submit", headers=headers, json=bad).status_code == 422
    # Partial Auto data stays unavailable and is hidden until the independent submission is saved.
    saved = client.post("/api/evaluations/graded/workspace/submit", headers=headers, json=ann)
    assert saved.status_code == 200, saved.text
    annotation_id = saved.json()["annotation_id"]
    score = saved.json()["score"]["metrics"]
    assert score["GC"]["value"] == 0 and (score["GC"]["numerator"], score["GC"]["denominator"]) == (0, 3)
    assert score["QR"]["value"] == 0 and score["Clarity"]["value"] == 0
    assert score["HRR"]["value"] == 4
    restored_annotation = client.get(f"/api/evaluations/graded/annotations/{annotation_id}", headers=headers).json()
    assert restored_annotation["claims"][0]["classification"] == "S"
    assert restored_annotation["ef_assessments"]["EF01"]["grade"] == 0
    assert restored_annotation["ef_assessments"]["EF01"]["omission_confirmed"] is True
    assert restored_annotation["notes"]["run"] == "synthetic test fixture"
    assert client.get(path, headers=headers).json()["auto"] is None
    assert client.get("/api/evaluations/graded/auto-evaluations/autoeval_0000000000000001?annotator_id=fixture-reviewer", headers=headers).status_code == 200
    assert client.get("/api/evaluations/graded/auto-evaluations/autoeval_0000000000000001?annotator_id=another-reviewer", headers=headers).status_code == 404
    assert client.post("/api/evaluations/graded/workspace/reveal-auto", headers=headers, json={"run_id": run["run_id"], "annotator_id": "fixture-reviewer"}).status_code == 200
    assert client.get(path, headers=headers).json()["auto"] is not None
    comparison = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers)
    assert comparison.status_code == 200, comparison.text
    assert comparison.json()["valid_pair"] is True
    assert comparison.json()["auto_status"] == "partial"
    assert comparison.json()["metric_comparison"]["GC"]["auto"]["value"] is None
    assert comparison.json()["metric_comparison"]["GC"]["difference"] is None
    assert comparison.json()["claim_alignment"][0]["status"] == "aligned"
    assert comparison.json()["claim_alignment"][1]["status"] == "unmatched"
    auto_dir = tmp_path / "isolated-review-fixtures" / "auto_evaluations_v2"
    (auto_dir / "alias_for_autoeval_0000000000000001.json").write_text(
        (auto_dir / "autoeval_0000000000000001.json").read_text(encoding="utf-8"), encoding="utf-8")
    bundle_response = client.get(f"/api/evaluations/graded/workspace/bundles/{run['run_id']}?annotator_id=fixture-reviewer", headers=headers)
    bundle_text = bundle_response.content.decode("utf-8")
    assert "Sales were 10 GBP." in bundle_text
    assert b'"value":1.0' in bundle_response.content
    bundle = bundle_response.json()
    assert bundle["bundle_version"] == 2
    assert bundle["audit_schema_version"] == "p04-experiment-audit-v1"
    audit = bundle["case"]["experiment_audit"]
    assert audit["auto_payload_export_gate"]["status"] == "open"
    exported_cache = next(x for x in audit["auto_stage_cache_records"] if x["storage_id"] == cache_id)
    assert exported_cache["record"] == cache_record and "export_gate" not in exported_cache
    exported_diagnostic = next(x for x in audit["provider_diagnostics"] if x["diagnostic_id"] == diagnostic_id)
    assert exported_diagnostic == diagnostic_record
    auto_export = next(x for x in bundle["case"]["auto_reports"] if x["evaluation_id"] == "autoeval_0000000000000001")
    auto_metrics = auto_export["score_detail"]["metrics"]
    for metric_id in ("QR", "Clarity"):
        rating = auto_metrics[metric_id]["human_rating_record"]
        assert rating["source"] == "auto_judgment"
        assert rating["rating_provenance"]["evaluation_id"] == auto_export["evaluation_id"]
        assert rating["rating_provenance"]["stage_identity"] == {
            "evaluation_id": auto_export["evaluation_id"], "stage": "auto_semantic_ef_qualification_citation_judgment",
            "prompt_version": "fixture-auto-judgment-v1", "provider": "fixture-provider", "model": "fixture-model"}
    assert auto_metrics["HRR"]["human_rating_record"]["source"] == "human_only_pending"
    saved_auto = get_json("auto_evaluations_v2", "autoeval_0000000000000001")
    assert saved_auto["score"]["metrics"]["QR"]["source"] == "human_annotation"
    assert "score_detail" not in saved_auto
    human_metric_records = audit["human_metric_details"][0]["metric_details"]["metrics"]
    assert human_metric_records["QR"]["human_rating_record"]["source"] == "human_annotation"
    assert human_metric_records["HRR"]["human_rating_record"]["source"] == "human_hrr_record"
    assert audit["identity"]["run_id"] == run["run_id"]
    assert audit["identity"]["output_hash"] == digest(run["summary"])
    assert audit["generation"]["status"] == "historical_trace_unavailable"
    assert audit["auto_evaluations"][0]["request_ledger"]["status"] == "partial_historical_trace"
    assert audit["auto_evaluations"][0]["request_ledger"]["fresh_resources"]["total_tokens"] is None
    assert audit["auto_evaluations"][0]["request_ledger"]["stage_usage"]
    assert audit["auto_evaluations"][0]["metric_details"]["schema_version"] == "p04-metric-detail-v1"
    assert audit["resource_ledgers"]["phases_are_separate"] is True
    assert bundle["manifest"]["experiment_audit_hash"] == digest(audit)
    for artifact in audit["artifact_manifest"]:
        assert artifact["status"] == "included"
    frozen_copy = {k: v for k, v in bundle["case"]["frozen_reference"].items()
                   if k not in ("reference_hash", "storage_id", "created_at")}
    assert digest(frozen_copy) == bundle["manifest"]["reference_hash"]
    assert digest(bundle["case"]["evidence"]) == bundle["manifest"]["evidence_hash"]
    assert bundle["manifest"]["dataset_included"] is False and bundle["manifest"]["offline_review_ready"] is True
    assert len(bundle["case"]["auto_reports"]) == 2
    assert len({item["evaluation_id"] for item in bundle["case"]["auto_reports"]}) == 2
    assert bundle["case"]["latest_comparable_auto_evaluation_id"] == "autoeval_0000000000000001"
    auto_export = client.get("/api/evaluations/graded/auto-evaluations?annotator_id=fixture-reviewer", headers=headers).json()
    assert len(auto_export["evaluations"]) == 2
    assert len({item["evaluation_id"] for item in auto_export["evaluations"]}) == 2
    bundle_set = client.get("/api/evaluations/graded/workspace/bundles?annotator_id=fixture-reviewer", headers=headers).json()
    assert bundle_set["bundle_type"] == "p04-review-handoff-set" and len(bundle_set["cases"]) == 1
    # No exact-output Auto report is reported as an explicit incompatible pair,
    # while a missing human report remains an API error for the client to show.
    for auto_id in ("autoeval_0000000000000001", "autoeval_0000000000000002"):
        auto_report = get_json("auto_evaluations_v2", auto_id)
        auto_report["source_identity"]["output_hash"] = "different-output-hash"
        put_json("auto_evaluations_v2", auto_id, auto_report)
    unavailable = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers)
    assert unavailable.status_code == 200
    assert unavailable.json()["valid_pair"] is False
    assert "No compatible Auto report" in unavailable.json()["reason"]
    missing_human = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/unknown-reviewer", headers=headers)
    assert missing_human.status_code == 404
    original = get_json("runs_v2", run["run_id"])
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "imported-review-fixtures"))
    imported = client.post("/api/evaluations/graded/workspace/bundles/import",
                           headers={**headers, "Content-Type": "application/json"}, content=bundle_response.content)
    assert imported.status_code == 200, imported.text
    assert imported.json()["withheld_auto_cache_records"] == 0
    assert get_json("auto_eval_cache_v2", cache_id) == cache_record
    assert get_json("provider_diagnostics", diagnostic_id) == diagnostic_record
    assert get_json("runs_v2", run["run_id"]) == original
    imported_ref_id = "gradedref_" + digest({"snapshot_id": ref["snapshot_id"], "reference_version": ref["reference_version"]})[:16]
    imported_ref = get_json("graded_references_v2", imported_ref_id)
    imported_ref_copy = {k: v for k, v in imported_ref.items() if k not in ("reference_hash", "storage_id", "created_at")}
    assert digest(imported_ref_copy) == imported_ref["reference_hash"] == bundle["manifest"]["reference_hash"]
    restored_case = client.get(path, headers=headers).json()
    assert restored_case["output"] == run["summary"]
    assert restored_case["reference_hash"] == ref["reference_hash"]
    assert restored_case["human_annotation_id"] == annotation_id
    assert restored_case["human_score"]["metrics"]["GC"]["value"] == score["GC"]["value"]
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "imported-set-review-fixtures"))
    imported_set = client.post("/api/evaluations/graded/workspace/bundles/import", headers=headers, json=bundle_set)
    assert imported_set.status_code == 200 and imported_set.json()["case_count"] == 1


def test_failed_run_is_not_scored_and_identity_mismatch_rejected(tmp_path, monkeypatch):
    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    run["status"] = "failed"; run["summary"] = None
    put_json("runs_v2", run["run_id"], run)
    response = client.get(f"/api/evaluations/graded/workspace/cases/{run['run_id']}?annotator_id=fixture-reviewer", headers=headers)
    assert response.status_code == 200 and response.json()["output_status"] == "failed" and response.json()["reference"] is None
    assert client.post("/api/evaluations/graded/hrr", headers=headers, json={"run_id": run["run_id"], "annotator_id": "fixture-reviewer", "rating": 4, "source_output_hash": digest(""), "independent_rating": True}).status_code == 422
    bundle = client.get(f"/api/evaluations/graded/workspace/bundles/{run['run_id']}?annotator_id=fixture-reviewer", headers=headers).json()
    bundle["manifest"]["output_hash"] = "wrong"
    assert client.post("/api/evaluations/graded/workspace/bundles/import", headers=headers, json=bundle).status_code == 409
    bundle["manifest"]["output_hash"] = digest("")
    bundle["manifest"]["reference_hash"] = "wrong-reference-hash"
    assert client.post("/api/evaluations/graded/workspace/bundles/import", headers=headers, json=bundle).status_code == 409


def test_bundle_evidence_reconstructs_deferred_snapshot_refs(monkeypatch):
    from app.v2 import api

    snapshot = {"queryable_views": [], "data_quality": []}
    reference = {"provenance": {}}
    run = {"run_id": "run_fixture"}
    tables = [
        {"view_ref": "VIEW01", "group_by": "country", "rows": [{"group": "France", "KPI01": 10}]},
        {"view_ref": "QUALITY01", "group_by": "quality_context", "rows": [{"condition_id": "RC01", "type": "missing_customer_id"}]},
    ]
    monkeypatch.setattr(api, "auto_reference_tables", lambda supplied_run, supplied_snapshot: tables)
    evidence = api._bundle_evidence(snapshot, reference, run)
    resolved = {item["evidence_id"]: item["value"] for item in evidence}
    assert resolved["VIEW01"]["rows"][0]["group"] == "France"
    assert resolved["QUALITY01"]["rows"][0]["condition_id"] == "RC01"
    assert resolved["RC01"]["type"] == "missing_customer_id"


def test_case_discovery_keeps_each_run_and_blocks_missing_snapshot_reference(tmp_path, monkeypatch):
    import copy

    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    second = {**run, "run_id": "run_0000000000000002", "method": "B2", "created_at": "2026-01-02T00:00:00Z"}
    put_json("runs_v2", second["run_id"], second)
    other_snapshot = copy.deepcopy(snapshot)
    other_snapshot["identity"].update(snapshot_id="snap_0000000000000002", scenario_id="S04", question_id="Q004")
    other_snapshot["generation_scenario"].update(scenario_id="S04", question_id="Q004")
    other_snapshot["provenance"].pop("snapshot_hash")
    other_snapshot["provenance"]["snapshot_hash"] = digest(other_snapshot)
    put_json("snapshots_v2", other_snapshot["identity"]["snapshot_id"], other_snapshot)
    unmatched = {**run, "run_id": "run_0000000000000003", "snapshot_id": other_snapshot["identity"]["snapshot_id"],
                 "source_snapshot_hash": other_snapshot["provenance"]["snapshot_hash"], "scenario_id": "S04", "question_id": "Q004",
                 "method": "B3", "created_at": "2026-01-03T00:00:00Z"}
    put_json("runs_v2", unmatched["run_id"], unmatched)

    response = client.get("/api/evaluations/graded/workspace/cases?annotator_id=fixture-reviewer", headers=headers)
    assert response.status_code == 200
    rows = {row["run_id"]: row for row in response.json()["cases"]}
    assert set(rows) == {run["run_id"], second["run_id"], unmatched["run_id"]}
    assert rows[run["run_id"]]["discovery_status"] == "selectable"
    assert rows[second["run_id"]]["discovery_status"] == "selectable"
    assert rows[second["run_id"]]["auto_status"] == "unavailable"
    assert rows[unmatched["run_id"]]["discovery_status"] == "blocked"
    assert rows[unmatched["run_id"]]["blocked_reason"] == (
        "No frozen DEV P04 reference matches snapshot snap_0000000000000002 (scenario S04, question Q004)."
    )
    auto_start = client.post("/api/evaluations/graded/workspace/auto/start", headers=headers,
                             json={"run_id": unmatched["run_id"]})
    assert auto_start.status_code == 200
    assert auto_start.json()["status"] == "blocked"
    assert auto_start.json()["blocked_reason"] == rows[unmatched["run_id"]]["blocked_reason"]
    blocked = client.get(f"/api/evaluations/graded/workspace/cases/{unmatched['run_id']}?annotator_id=fixture-reviewer", headers=headers)
    assert blocked.status_code == 404

    # A matching frozen reference unlocks independent review even when there is no Auto report.
    hrr = {"run_id": second["run_id"], "annotator_id": "fixture-reviewer", "rating": 4,
           "source_output_hash": digest(second["summary"]), "independent_rating": True}
    assert client.post("/api/evaluations/graded/hrr", headers=headers, json=hrr).status_code == 200
    case = client.get(f"/api/evaluations/graded/workspace/cases/{second['run_id']}?annotator_id=fixture-reviewer", headers=headers)
    assert case.status_code == 200 and case.json()["reference"] is not None and case.json()["auto"] is None


def test_selected_three_baseline_experiment_bundle_is_coherent_and_roundtrips(tmp_path, monkeypatch):
    client, headers, ref, first, snapshot = _fixture(tmp_path, monkeypatch)
    runs = [first]
    for index, method in ((2, "B2"), (3, "B3")):
        run = {**first, "run_id": f"run_{index:016x}", "method": method,
               "created_at": f"2026-01-0{index}T00:00:00Z"}
        put_json("runs_v2", run["run_id"], run)
        runs.append(run)
    query = "&".join("run_ids=" + run["run_id"] for run in runs)
    exported = client.get(f"/api/evaluations/graded/workspace/bundles?annotator_id=fixture-reviewer&{query}", headers=headers)
    assert exported.status_code == 200, exported.text
    bundle = exported.json()
    assert bundle["bundle_version"] == 2
    assert bundle["manifest"]["baseline_by_run"] == {run["run_id"]: run["method"] for run in runs}
    assert bundle["manifest"]["run_ids"] == [run["run_id"] for run in runs]
    assert {case["case"]["run"]["method"] for case in bundle["cases"]} == {"B1", "B2", "B3"}
    assert all(case["case"]["experiment_audit"]["identity"]["snapshot_id"] == snapshot["identity"]["snapshot_id"]
               for case in bundle["cases"])
    assert all(case["case"]["experiment_audit"]["identity"]["reference_hash"] == ref["reference_hash"]
               for case in bundle["cases"])
    assert all(not case["case"]["auto_reports"] for case in bundle["cases"])
    first_audit = bundle["cases"][0]["case"]["experiment_audit"]["auto_report_availability"]
    assert first_audit["status"] == "withheld_until_independent_human_submission"
    assert first_audit["withheld_count"] == 2
    assert bundle["manifest"]["package_hash"] == digest(bundle["cases"])

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "imported-selected-experiment"))
    imported = client.post("/api/evaluations/graded/workspace/bundles/import", headers=headers, json=bundle)
    assert imported.status_code == 200, imported.text
    assert imported.json()["case_count"] == 3
    for run in runs:
        restored = client.get(f"/api/evaluations/graded/workspace/cases/{run['run_id']}?annotator_id=fixture-reviewer", headers=headers)
        assert restored.status_code == 200
        assert restored.json()["output_hash"] == digest(run["summary"])


def test_bundle_evidence_resolves_selected_facts_and_b3_tool_views():
    from app.v2.api import _bundle_evidence

    snapshot = {"queryable_views": [{"view_ref": "view_frozen", "rows": [{"group": "A"}]}]}
    run = {"generation_input": {"selected_facts": [{"fact_id": "FACT00001", "text": "Selected evidence"}]},
           "operation_history": [{"result": {"view_ref": "view_ranked", "rows": [{"group": "A", "rank": 1}]}}],
           "experiment_trace": {"requests": [{"tool_result": {"view_ref": "view_observed", "rows": [{"group": "B"}]}}]}}
    evidence = {row["evidence_id"]: row["value"] for row in _bundle_evidence(snapshot, {}, run)}
    assert evidence["FACT00001"]["text"] == "Selected evidence"
    assert evidence["view_ranked"]["rows"][0]["rank"] == 1
    assert evidence["view_observed"]["rows"][0]["group"] == "B"
    assert "view_frozen" in evidence


def test_auto_job_queue_is_exact_run_deduplicated_and_status_only(tmp_path, monkeypatch):
    from fastapi import BackgroundTasks
    from app.v2.auto_jobs import _ACTIVE_JOB_IDS, enqueue_auto

    client, headers, ref, run, _ = _fixture(tmp_path, monkeypatch)
    tasks = BackgroundTasks()
    queued = enqueue_auto(run["run_id"], run_task=tasks, retry=True)
    duplicate = enqueue_auto(run["run_id"], run_task=tasks)
    assert queued["job_id"] == duplicate["job_id"]
    assert queued["run_id"] == run["run_id"] and queued["output_hash"] == digest(run["summary"])
    assert queued["reference_hash"] == ref["reference_hash"]
    assert queued["status"] == "queued" and len(tasks.tasks) == 1
    _ACTIVE_JOB_IDS.discard(queued["job_id"])


def test_failed_auto_job_is_offered_as_retryable_for_the_exact_saved_run(tmp_path, monkeypatch):
    from fastapi import BackgroundTasks
    from app.v2.auto_evaluation import AUTO_EF_VERSION, AUTO_PROMPT_VERSION, AUTO_REPORT_VERSION, _evaluator_config
    from app.v2.graded_evaluation import SCORER_VERSION
    from app.v2.auto_jobs import _ACTIVE_JOB_IDS, enqueue_auto, latest_auto_state

    client, headers, ref, run, _ = _fixture(tmp_path, monkeypatch)
    output_hash = digest(run["summary"])
    config = _evaluator_config()
    job_key = digest({"run_id": run["run_id"], "snapshot_id": run["snapshot_id"], "output_hash": output_hash,
        "reference_hash": ref["reference_hash"], "evaluator_version": AUTO_REPORT_VERSION,
        "ef_version": AUTO_EF_VERSION, "judgment_prompt": AUTO_PROMPT_VERSION,
        "evaluator_config": config, "scorer_version": SCORER_VERSION, "mode": "strict"})
    failed_id = "autojob_00000000000000f1"
    put_json("auto_evaluation_jobs_v2", failed_id, {"job_id": failed_id, "job_key": job_key,
        "run_id": run["run_id"], "snapshot_id": run["snapshot_id"], "output_hash": output_hash,
        "reference_hash": ref["reference_hash"], "scoring_mode": "strict", "status": "failed",
        "error_type": "AttributeError", "attempt": 1, "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z"})
    state = latest_auto_state(run["run_id"], output_hash, ref["reference_hash"], ref)
    assert state["status"] == "failed" and state["retryable"] is True
    tasks = BackgroundTasks()
    retried = enqueue_auto(run["run_id"], run_task=tasks, retry=True)
    assert retried["status"] == "queued" and retried["run_id"] == run["run_id"]
    assert retried["attempt"] == 2 and retried["previous_attempt_id"] == failed_id
    assert len(tasks.tasks) == 1
    _ACTIVE_JOB_IDS.discard(retried["job_id"])


def test_failed_worker_persists_sanitized_traceback_and_failed_stage(tmp_path, monkeypatch):
    from app.v2 import auto_jobs

    client, headers, ref, run, _ = _fixture(tmp_path, monkeypatch)
    job_id = "autojob_00000000000000f2"
    put_json("auto_evaluation_jobs_v2", job_id, {
        "job_id": job_id, "run_id": run["run_id"], "status": "queued", "attempt": 1,
        "output_hash": digest(run["summary"]), "reference_hash": ref["reference_hash"],
        "created_at": "2026-01-02T00:00:00Z"})

    def raise_saved_failure(*args, **kwargs):
        raise AttributeError("fixture None.get failure")

    monkeypatch.setattr(auto_jobs, "evaluate_saved_run", raise_saved_failure)
    failed = auto_jobs.execute_auto_job(job_id)
    assert failed["status"] == "failed"
    assert failed["failed_stage"] == "test_review_workspace.raise_saved_failure"
    trace = failed["failure_trace"]
    assert trace["schema_version"] == "p04-auto-failure-trace-v1"
    assert trace["frames"][-1]["file"].endswith("test_review_workspace.py")
    assert isinstance(trace["frames"][-1]["line"], int)
    assert "locals" not in trace


def test_failed_stage_uses_enclosing_pipeline_function_for_generator_frames():
    from app.v2.auto_jobs import _failed_stage_from_frames

    frames = [
        {"file": "backend/app/v2/auto_pilot.py", "line": 1172, "function": "_span_gaps"},
        {"file": "backend/app/v2/auto_pilot.py", "line": 1180, "function": "<genexpr>"},
    ]
    assert _failed_stage_from_frames(frames) == "auto_pilot._span_gaps"


def test_case_api_reports_newer_failed_job_over_older_saved_report(tmp_path, monkeypatch):
    client, headers, ref, run, _ = _fixture(tmp_path, monkeypatch)
    from app.v2.api import _auto_has_independent_submission
    from app.v2.analytics import digest as hash_value

    annotator_id = "fixture-reviewer"
    annotation_id = "annotation_0000000000000001"
    human = {"annotation_id": annotation_id, "run_id": run["run_id"], "annotator_id": annotator_id,
             "reference_hash": ref["reference_hash"], "output_hash": digest(run["summary"]),
             "annotation_status": "complete", "annotation_mode": "strict", "submitted_at": "2026-01-02T00:00:00Z",
             "revision": 1, "protocol_version": "P04-graded-v2"}
    put_json("graded_annotations_v2", annotation_id, human)
    hrr_id = "hrr_" + hash_value({"run_id": run["run_id"], "annotator_id": annotator_id})[:16]
    put_json("p04_hrr_v2", hrr_id, {"hrr_id": hrr_id, "run_id": run["run_id"], "annotator_id": annotator_id,
                                      "rating": 4})
    exposure_id = "exposure_" + hash_value({"run_id": run["run_id"], "annotator_id": annotator_id,
                                              "annotation_id": annotation_id})[:16]
    put_json("graded_auto_exposures_v2", exposure_id, {"exposure_id": exposure_id, "run_id": run["run_id"],
        "annotator_id": annotator_id, "annotation_id": annotation_id, "reference_hash": ref["reference_hash"],
        "output_hash": digest(run["summary"])})
    failed_id = "autojob_00000000000000f3"
    put_json("auto_evaluation_jobs_v2", failed_id, {"job_id": failed_id, "run_id": run["run_id"],
        "snapshot_id": run["snapshot_id"], "output_hash": digest(run["summary"]), "reference_hash": ref["reference_hash"],
        "scoring_mode": "strict", "status": "failed", "attempt": 2,
        "error_type": "AttributeError", "blocked_reason": "None.get", "created_at": "2026-01-03T00:00:00Z",
        "updated_at": "2026-01-03T00:01:00Z"})
    response = client.get(f"/api/evaluations/graded/workspace/cases/{run['run_id']}?annotator_id={annotator_id}",
                          headers=headers)
    assert response.status_code == 200
    case = response.json()
    assert case["auto_status"] == "failed"
    assert case["auto_retryable"] is True
    assert case["auto_diagnostic"] == "None.get"


def test_normal_auto_start_does_not_reuse_or_surface_a_completed_replay_job(tmp_path, monkeypatch):
    from fastapi import BackgroundTasks
    from app.v2.auto_evaluation import AUTO_EF_VERSION, AUTO_PROMPT_VERSION, AUTO_REPORT_VERSION, _evaluator_config
    from app.v2.graded_evaluation import SCORER_VERSION
    from app.v2.auto_jobs import _ACTIVE_JOB_IDS, enqueue_auto, latest_auto_state

    client, headers, ref, run, _ = _fixture(tmp_path, monkeypatch)
    output_hash = digest(run["summary"])
    config = _evaluator_config()
    job_key = digest({"run_id": run["run_id"], "snapshot_id": run["snapshot_id"], "output_hash": output_hash,
                      "reference_hash": ref["reference_hash"], "evaluator_version": AUTO_REPORT_VERSION,
                      "ef_version": AUTO_EF_VERSION, "judgment_prompt": AUTO_PROMPT_VERSION,
                      "evaluator_config": config, "scorer_version": SCORER_VERSION, "mode": "strict"})
    replay_id = "autoeval_0000000000000091"
    replay = {"evaluation_id": replay_id, "run_id": run["run_id"], "snapshot_id": run["snapshot_id"],
        "source_identity": {"output_hash": output_hash}, "reference_identity": {"reference_hash": ref["reference_hash"]},
        "annotation_mode": "strict", "execution_status": "completed", "auto_evaluation_version": AUTO_REPORT_VERSION,
        "evaluator_versions": {"ef_judgment": AUTO_EF_VERSION, "judgment_prompt": AUTO_PROMPT_VERSION},
        "evaluator_identity": {"judgment_config_hash": digest(config), "judgment_provider": config.get("provider"),
                               "judgment_model": config.get("model")},
        "score": {"scorer_version": SCORER_VERSION}, "cache_provenance": {"replay_mode": "OFFLINE_CACHED_RESPONSES"}}
    put_json("auto_evaluations_v2", replay_id, replay)
    old_job_id = "autojob_0000000000000091"
    put_json("auto_evaluation_jobs_v2", old_job_id, {"job_id": old_job_id, "job_key": job_key,
        "run_id": run["run_id"], "output_hash": output_hash, "reference_hash": ref["reference_hash"],
        "scoring_mode": "strict", "status": "completed", "evaluation_id": replay_id, "attempt": 1,
        "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"})
    stale_state = latest_auto_state(run["run_id"], output_hash, ref["reference_hash"], ref)
    assert stale_state["status"] == "failed" and stale_state["error_type"] == "StaleAutoJobReport"
    assert stale_state["linked_evaluation_id"] == replay_id and stale_state["evaluation_id"] is None
    assert "diagnostic replay" in stale_state["blocked_reason"]
    tasks = BackgroundTasks()
    queued = enqueue_auto(run["run_id"], run_task=tasks)
    assert queued["status"] == "queued" and queued["job_id"] != old_job_id
    assert queued["previous_attempt_id"] == old_job_id and len(tasks.tasks) == 1
    duplicate = enqueue_auto(run["run_id"], run_task=tasks)
    assert duplicate["job_id"] == queued["job_id"] and len(tasks.tasks) == 1
    _ACTIVE_JOB_IDS.discard(queued["job_id"])


def _install_comparison_fixture(client, ref, run, snapshot, *, duplicate=False, output=None,
                                human_first_end_adjustment=-1, human_second_end_adjustment=0):
    from app.v2.auto_evaluation import AUTO_EF_VERSION, AUTO_PROMPT_VERSION, _evaluator_config
    from app.v2.graded_evaluation import SCORER_VERSION

    output = output or "Top three: Alpha, Beta, Gamma. Data quality rate: 24%."
    run = {**run, "summary": output}
    put_json("runs_v2", run["run_id"], run)
    report = get_json("auto_evaluations_v2", "autoeval_0000000000000001")
    report.update({"run_id": run["run_id"], "snapshot_id": run["snapshot_id"],
                   "auto_evaluation_version": AUTO_REPORT_VERSION, "execution_status": "completed",
                   "annotation_mode": "strict", "reference_identity": {"reference_hash": ref["reference_hash"]},
                   "evaluator_versions": {"ef_judgment": AUTO_EF_VERSION, "judgment_prompt": AUTO_PROMPT_VERSION},
                   "source_identity": {"run_id": run["run_id"], "snapshot_id": run["snapshot_id"],
                                       "snapshot_hash": snapshot["provenance"]["snapshot_hash"],
                                       "output_hash": digest(output)},
                   "auto_assessment": {"execution_status": "completed", "claims": []},
                   "score": {"scorer_version": SCORER_VERSION, "metrics": {}}})
    config = _evaluator_config()
    report["evaluator_identity"] = {"judgment_config_hash": digest(config),
                                    "judgment_provider": config.get("provider"),
                                    "judgment_model": config.get("model")}
    first_end = output.index(". ") + 1
    second_start = output.index("Data quality") if "Data quality" in output else output.index("Data-quality")
    second_end = len(output)
    auto_claims = [
        {"claim_id": "AC001", "text": output[:first_end],
         "span": {"start": 0, "end": first_end},
         "model_reported_span": {"start": 1, "end": first_end - 1}, "classification": "S"},
        {"claim_id": "AC002", "text": output[second_start:second_end],
         "span": {"start": second_start, "end": second_end},
         "model_reported_span": {"start": second_start - 2, "end": second_end + 1}, "classification": "U"},
    ]
    if duplicate:
        auto_claims.append({**auto_claims[-1], "claim_id": "AC002_DUP"})
    report["auto_assessment"]["claims"] = auto_claims
    put_json("auto_evaluations_v2", report["evaluation_id"], report)
    human = {"annotation_id": "gradedann_0123456789abcdef", "run_id": run["run_id"], "annotator_id": "fixture-reviewer",
             "protocol_version": "P04-graded-v2", "annotation_status": "complete", "annotation_mode": "strict",
             "scoring_version": SCORER_VERSION, "submitted_at": "2026-01-02T00:00:00Z", "revision": 1,
             "snapshot_hash": snapshot["provenance"]["snapshot_hash"], "output_hash": digest(output),
             "reference_hash": ref["reference_hash"],
             "claims": [
                 {"claim_id": "HC001", "text": output[:first_end + human_first_end_adjustment], "start": 0, "end": first_end + human_first_end_adjustment, "classification": "U"},
                 {"claim_id": "HC002", "text": output[second_start:second_end + human_second_end_adjustment], "start": second_start, "end": second_end + human_second_end_adjustment, "classification": "S"},
             ], "excluded_claims": [], "ef_assessments": {}, "score": {"scorer_version": SCORER_VERSION, "metrics": {}}}
    put_json("graded_annotations_v2", human["annotation_id"], human)
    exposure = {"exposure_id": "exposure_0123456789abcdef", "run_id": run["run_id"], "annotator_id": "fixture-reviewer",
                "annotation_id": human["annotation_id"], "reference_hash": ref["reference_hash"],
                "output_hash": digest(output)}
    put_json("graded_auto_exposures_v2", exposure["exposure_id"], exposure)
    return run, report


@pytest.mark.parametrize("method", ["B1", "B2", "B3"])
def test_shared_alignment_uses_validated_final_spans_and_boundary_normalization(tmp_path, monkeypatch, method):
    client, headers, ref, initial_run, snapshot = _fixture(tmp_path, monkeypatch)
    run = {**initial_run, "method": method}
    put_json("runs_v2", run["run_id"], run)
    run, _ = _install_comparison_fixture(client, ref, run, snapshot)

    response = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["valid_pair"] is True
    by_id = {row["human_claim_id"]: row for row in result["claim_alignment"]}
    assert by_id["HC001"]["status"] == "aligned"
    assert by_id["HC001"]["match_type"] == "boundary_normalized"
    assert by_id["HC001"]["alignment_reason"] == "same_occurrence_after_boundary_normalization"
    assert by_id["HC002"]["status"] == "aligned"  # Canonical span wins over the incorrect model proposal.
    assert by_id["HC002"]["match_type"] == "exact"
    assert by_id["HC002"]["auto_candidate_ids"] == ["AC002"]


@pytest.mark.parametrize("method", ["B1", "B2", "B3"])
def test_requested_run_boundary_differences_align_and_keep_original_spans(tmp_path, monkeypatch, method):
    client, headers, ref, initial_run, snapshot = _fixture(tmp_path, monkeypatch)
    output = (
        "The three countries with the highest Gross Positive Sales Value (KPI01 in GBP) in March 2011 were the "
        "**United Kingdom**, **Netherlands**, and **EIRE** (Republic of Ireland). "
        "Data-quality limitations apply to customer-level analysis (KPI06) due to missing CustomerID records (24% missing)."
    )
    assert len(output.split(". ")[0] + ".") == 174
    assert len(output) == 289
    run, _ = _install_comparison_fixture(
        client, ref, {**initial_run, "method": method}, snapshot, output=output,
        human_first_end_adjustment=1, human_second_end_adjustment=-1)
    response = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["claim_alignment_policy_version"] == "p04-claim-alignment-boundary-normalization-v1"
    aligned = {row["human_claim_id"]: row for row in result["claim_alignment"]}
    assert (aligned["HC001"]["human_span"]["start"], aligned["HC001"]["human_span"]["end"]) == (0, 175)
    assert aligned["HC001"]["auto_candidate_spans"][0]["start"] == 0
    assert aligned["HC001"]["auto_candidate_spans"][0]["end"] == 174
    assert aligned["HC001"]["match_type"] == "boundary_normalized"
    assert aligned["HC001"]["status"] == "aligned"
    assert (aligned["HC002"]["human_span"]["start"], aligned["HC002"]["human_span"]["end"]) == (175, 288)
    assert (aligned["HC002"]["auto_candidate_spans"][0]["start"], aligned["HC002"]["auto_candidate_spans"][0]["end"]) == (175, 289)
    assert aligned["HC002"]["match_type"] == "boundary_normalized"
    assert aligned["HC002"]["status"] == "aligned"


def test_alignment_marks_duplicate_exact_candidates_ambiguous_and_rejects_other_output(tmp_path, monkeypatch):
    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    run, report = _install_comparison_fixture(client, ref, run, snapshot, duplicate=True)
    response = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers)
    aligned = {row["human_claim_id"]: row for row in response.json()["claim_alignment"]}
    assert aligned["HC002"]["status"] == "ambiguous"
    assert aligned["HC002"]["auto_candidate_ids"] == ["AC002", "AC002_DUP"]

    report["source_identity"]["output_hash"] = "different-output"
    put_json("auto_evaluations_v2", report["evaluation_id"], report)
    rejected = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers)
    assert rejected.status_code == 200 and rejected.json()["valid_pair"] is False
    assert rejected.json()["claim_alignment"] == []
    report["source_identity"]["output_hash"] = digest(run["summary"])
    report["run_id"] = "run_9999999999999999"
    report["source_identity"]["run_id"] = "run_9999999999999999"
    put_json("auto_evaluations_v2", report["evaluation_id"], report)
    cross_run = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers)
    assert cross_run.status_code == 200 and cross_run.json()["valid_pair"] is False
    assert cross_run.json()["claim_alignment"] == []


def test_boundary_normalization_preserves_numbers_entities_and_internal_periods():
    from app.v2.api import _claim_alignment_candidates, _normalize_claim_boundary

    def view(text, start, *, identity="same-output"):
        normalized, norm_start, norm_end = _normalize_claim_boundary(text, start, start + len(text))
        return {"valid": True, "source_identity": identity, "text": text,
                "start": start, "end": start + len(text), "normalized_text": normalized,
                "normalized_start": norm_start, "normalized_end": norm_end}

    # Only outer whitespace and one terminal sentence mark can change.
    base = view("Revenue was 24.1%.", 0)
    assert base["normalized_text"] == "Revenue was 24.1%"
    assert _claim_alignment_candidates(view("Revenue was 24.1%", 0), [base])[1] == "boundary_normalized"
    for changed in ("Revenue was 24%.", "Revenue was -24.1%.", "Revenue was 24.1 GBP.",
                    "Revenue was 24.1%..", "Revenue was 24.1% in Netherlands."):
        assert not _claim_alignment_candidates(view("Revenue was 24.1%.", 0), [view(changed, 0)])[0]
    assert not _claim_alignment_candidates(view("Country: United Kingdom.", 0),
                                           [view("Country: Netherlands.", 0)])[0]


def test_repeated_identical_text_at_different_source_locations_is_not_arbitrarily_matched():
    from app.v2.api import _claim_alignment_candidates, _normalize_claim_boundary

    identity = {"run_id": "run_same", "snapshot_id": "snap_same", "snapshot_hash": "s",
                "output_hash": "o", "reference_hash": "r"}
    text = "Value was 24%. Value was 24%."

    def canonical(start, end):
        quote = text[start:end]
        normalized, norm_start, norm_end = _normalize_claim_boundary(quote, start, end)
        return {"valid": True, "source_identity": identity, "text": quote, "start": start, "end": end,
                "normalized_text": normalized, "normalized_start": norm_start, "normalized_end": norm_end}

    first_start = 0
    first_end = text.index(".") + 1
    second_start = text.index("Value", first_end)
    second_end = len(text)
    human = canonical(first_start, first_end - 1)  # Missing final punctuation at occurrence one.
    candidate_elsewhere = canonical(second_start, second_end)
    matches, match_type = _claim_alignment_candidates(human, [candidate_elsewhere])
    assert matches == [] and match_type is None


def test_legacy_auto_quote_uses_resolved_span_not_model_offsets():
    from app.v2.api import _canonical_review_claim

    output = "prefix legacy quote suffix"
    expected = {"run_id": "run_1234567890abcdef", "snapshot_id": "snap_1234567890abcdef",
                "snapshot_hash": "snapshot-hash", "output_hash": digest(output), "reference_hash": "reference-hash"}
    report = {"run_id": expected["run_id"], "snapshot_id": expected["snapshot_id"],
              "source_identity": {key: expected[key] for key in ("run_id", "snapshot_id", "snapshot_hash", "output_hash")},
              "reference_identity": {"reference_hash": expected["reference_hash"]}}
    claim = {"claim_id": "AC_LEGACY", "quote": "legacy quote",
             "span": {"resolved": {"start": 7, "end": 19}, "model_reported": {"start": 6, "end": 18}}}
    normalized = _canonical_review_claim(claim, expected, output, owner="auto", report=report)
    assert normalized["valid"] is True
    assert (normalized["claim_id"], normalized["text"], normalized["start"], normalized["end"]) == (
        "AC_LEGACY", "legacy quote", 7, 19)


def test_b3_stale_completed_report_is_diagnosed_and_current_report_is_selected(tmp_path, monkeypatch):
    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    run["method"] = "B3"
    run, report = _install_comparison_fixture(client, ref, run, snapshot)
    report.setdefault("evaluator_versions", {})["extraction_prompt"] = auto_pilot.EXTRACTION_PROMPT_VERSION
    put_json("auto_evaluations_v2", report["evaluation_id"], report)
    old_id = "autoeval_aaaaaaaaaaaaaaaa"
    stale_report = {**report, "evaluation_id": old_id,
                    "auto_evaluation_version": "p04-auto-evaluation-v9-obsolete",
                    "evaluator_versions": {"judgment_prompt": "old-prompt"},
                    "created_at": "2026-01-03T00:00:00Z"}
    put_json("auto_evaluations_v2", old_id, stale_report)
    stale_job = {"job_id": "autojob_aaaaaaaaaaaaaaaa", "run_id": run["run_id"],
                 "output_hash": digest(run["summary"]), "reference_hash": ref["reference_hash"],
                 "scoring_mode": "strict", "status": "completed", "evaluation_id": old_id,
                 "attempt": 1, "created_at": "2026-01-03T00:00:00Z", "updated_at": "2026-01-03T00:00:00Z"}
    put_json("auto_evaluation_jobs_v2", stale_job["job_id"], stale_job)

    rows = client.get("/api/evaluations/graded/workspace/cases?annotator_id=fixture-reviewer", headers=headers).json()["cases"]
    selected = next(x for x in rows if x["run_id"] == run["run_id"])
    assert selected["auto_status"] == "completed"
    assert selected["auto_evaluation_id"] == report["evaluation_id"]
    assert selected["auto_linked_evaluation_id"] == old_id
    assert "incompatible" in selected["auto_diagnostic"]
    comparison = client.get(f"/api/evaluations/graded/workspace/comparison/{run['run_id']}/fixture-reviewer", headers=headers).json()
    assert comparison["valid_pair"] is True and comparison["auto_evaluation_id"] == report["evaluation_id"]

    normal_job = {**stale_job, "job_id": "autojob_bbbbbbbbbbbbbbbb", "evaluation_id": report["evaluation_id"],
                  "created_at": "2026-01-04T00:00:00Z", "updated_at": "2026-01-04T00:00:00Z"}
    put_json("auto_evaluation_jobs_v2", normal_job["job_id"], normal_job)
    rows = client.get("/api/evaluations/graded/workspace/cases?annotator_id=fixture-reviewer", headers=headers).json()["cases"]
    selected = next(x for x in rows if x["run_id"] == run["run_id"])
    assert selected["auto_status"] == "completed" and selected["auto_evaluation_id"] == report["evaluation_id"]
    assert selected["auto_diagnostic"] is None and selected["auto_retryable"] is False


@pytest.mark.parametrize("report_state", ["missing", "obsolete"])
def test_completed_job_with_missing_or_incompatible_report_is_actionable_not_completed(tmp_path, monkeypatch, report_state):
    from app.v2.auto_jobs import latest_auto_state

    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    job_id = "autojob_0123456789abcdef" if report_state == "missing" else "autojob_fedcba9876543210"
    job = {"job_id": job_id, "run_id": run["run_id"], "output_hash": digest(run["summary"]),
           "reference_hash": ref["reference_hash"], "scoring_mode": "strict", "status": "completed",
           "evaluation_id": "autoeval_missing" if report_state == "missing" else "autoeval_0000000000000001",
           "attempt": 1, "created_at": "2026-01-03T00:00:00Z", "updated_at": "2026-01-03T00:00:00Z"}
    put_json("auto_evaluation_jobs_v2", job["job_id"], job)
    if report_state == "obsolete":
        report = get_json("auto_evaluations_v2", job["evaluation_id"])
        report["auto_evaluation_version"] = "obsolete-version"
        put_json("auto_evaluations_v2", job["evaluation_id"], report)
    state = latest_auto_state(run["run_id"], digest(run["summary"]), ref["reference_hash"], ref)
    assert state["status"] == "failed" and state["error_type"] == "StaleAutoJobReport"
    assert state["evaluation_id"] is None and state["linked_evaluation_id"] == job["evaluation_id"]
    rows = client.get("/api/evaluations/graded/workspace/cases?annotator_id=fixture-reviewer", headers=headers).json()["cases"]
    selected = next(x for x in rows if x["run_id"] == run["run_id"])
    assert selected["auto_status"] == ("partial" if report_state == "missing" else "failed")
    assert selected["auto_retryable"] is True
    assert selected["auto_evaluation_id"] == ("autoeval_0000000000000001" if report_state == "missing" else None)
    assert selected["auto_blocked_reason"] and "Retry Auto" in selected["auto_blocked_reason"]


def test_retrospective_dev_adoption_review_and_offline_bundle_roundtrip(tmp_path, monkeypatch):
    import hashlib
    import pandas as pd

    from app.storage import save_dataset
    from app.v2.analytics import FrozenScope, Preparation, make_view

    data_dir = tmp_path / "retrospective-adoption-fixtures"
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("EVALUATOR_API_KEY", "fixture-key")
    monkeypatch.setenv("GENERATION_PROVIDER", "mock")
    frame = pd.DataFrame({
        "invoice_no": ["UK1", "NL1", "IE1", "FR1"], "stock_code": ["A", "B", "C", "D"],
        "description": ["UK item", "Dutch item", "Irish item", "French item"], "quantity": [1, 1, 1, 1],
        "invoice_date": pd.to_datetime(["2011-03-01"] * 4), "unit_price": [586230.28, 22416.49, 22197.51, 100.0],
        "customer_id": ["1", "2", "3", "4"], "country": ["United Kingdom", "Netherlands", "EIRE", "France"],
    })
    dataset_ids = ["dataset_0000000000000001", "dataset_0000000000000002"]
    for dataset_id in dataset_ids:
        save_dataset(dataset_id, frame)
    csv_hashes = [hashlib.sha256((data_dir / "datasets" / f"{ident}.csv").read_bytes()).hexdigest() for ident in dataset_ids]
    assert csv_hashes[0] == csv_hashes[1]
    preprocessing = {"canonical_columns": list(frame.columns), "processed_row_count": len(frame),
                     "transformations": ["fixture-normalized"]}
    validation = {"row_count": len(frame), "duplicate_rows": 0}
    for dataset_id, csv_hash in zip(dataset_ids, csv_hashes):
        put_json("dataset_meta", dataset_id, {"dataset_id": dataset_id, "sha256": csv_hash,
                  "preprocessing": preprocessing, "validation": validation})

    scope = {"analysis_period": {"start": "2011-03-01", "end": "2011-03-31"},
             "comparison_enabled": False, "comparison_period": None,
             "filters": {"country": None, "product": None}, "permitted_groupings": ["none", "country"]}
    preparation = {"version": "views-v2.0", "kpi_ids": ["KPI01"], "group_by": "country"}
    def make_fixture_snapshot(snapshot_id, dataset_id, materialized):
        scenario = {"scenario_id": "S04", "question_id": "Q004",
                    "question": "Which three countries generated the highest Gross Positive Sales Value in March 2011?",
                    "question_type": "ranking", "role_goal": "Identify leading countries by sales value.",
                    "scope": scope, "preparation": preparation, "snapshot_id": snapshot_id,
                    "analytical_source_refs": []}
        identity = {"snapshot_id": snapshot_id, "dataset_id": dataset_id, "dataset_hash": csv_hashes[0],
                    "scenario_id": "S04", "question_id": "Q004", "schema_version": "2.0",
                    "kpi_dictionary_version": "v1.1", "preprocessing_version": "v1"}
        view = make_view(frame, FrozenScope.model_validate(scope), Preparation.model_validate(preparation), source_hash=csv_hashes[0])
        views = [view] if materialized else []
        scenario["analytical_source_refs"] = [view["view_ref"]] if materialized else []
        snapshot = {"identity": identity, "generation_scenario": scenario, "frozen_scope": scope,
                    "analytical_primitives": {"preparation": preparation, "materialization": "prepared" if materialized else "deferred"},
                    "queryable_views": views, "data_quality": [],
                    "provenance": {"created_at": "2026-01-01T00:00:00Z", "preparation_version": "views-v2.0",
                                   "processed_source_hash": csv_hashes[0]}}
        snapshot["provenance"]["snapshot_hash"] = digest(snapshot)
        put_json("snapshots_v2", snapshot_id, snapshot)
        return snapshot, view

    source_snapshot, view = make_fixture_snapshot("snap_0000000000000001", dataset_ids[0], True)
    target_snapshot, _ = make_fixture_snapshot("snap_0000000000000002", dataset_ids[1], False)
    ranked = sorted(view["rows"], key=lambda row: row["KPI01"], reverse=True)[:3]
    facts = []
    for rank, row in enumerate(ranked, 1):
        country, amount = row["group"], f"{row['KPI01']:,.2f}"
        facts.extend([
            {"fact_id": f"S04-PROPOSED-EF{rank * 2 - 1:02d}", "statement": f"Country ranked #{rank} by March KPI01",
             "weight": 3, "weight_reason": "Fixture rank weight", "anchors": {"0": f"Omits {country}.", "1": f"Misranks {country}.", "2": f"Names {country} without order.", "3": f"Names {country} at position #{rank}."},
             "allowed_grades": [0, 1, 2, 3], "evidence_refs": [view["view_ref"]]},
            {"fact_id": f"S04-PROPOSED-EF{rank * 2:02d}", "statement": f"March KPI01 for the country ranked #{rank}",
             "weight": 2, "weight_reason": "Fixture value weight", "anchors": {"0": f"Omits {country} value {amount} GBP.", "1": "Unused fixture anchor.",
             "2": "Correct value is traceable with an explicit contradiction.", "3": f"States {country} March value as {amount} GBP."},
             "allowed_grades": [0, 2, 3], "evidence_refs": [view["view_ref"]]},
        ])
    source_ref = {"protocol_version": "P04-graded-v2", "reference_version": "S04-approved-fixture-v1",
                  "scenario_id": "S04", "snapshot_id": source_snapshot["identity"]["snapshot_id"],
                  "dataset_hash": csv_hashes[0], "question_id": "Q004", "citation_policy": "all_factual",
                  "expected_facts": facts, "required_qualifications": [], "reference_status": "FROZEN", "split": "DEV",
                  "provenance": {"gold_view_ref": view["view_ref"], "gold_result_hash": view["provenance"]["result_hash"], "approval": "fixture"}}
    source_ref["reference_hash"] = digest(source_ref)
    source_ref["storage_id"] = "gradedref_0000000000000001"
    source_ref["created_at"] = "2026-01-01T00:00:00Z"
    put_json("graded_references_v2", source_ref["storage_id"], source_ref)
    run_ids = {"B1": "run_0000000000000001", "B2": "run_0000000000000002", "B3": "run_0000000000000003"}
    for method, run_id in run_ids.items():
        put_json("runs_v2", run_id, {"run_id": run_id, "snapshot_id": target_snapshot["identity"]["snapshot_id"],
                  "source_snapshot_hash": target_snapshot["provenance"]["snapshot_hash"], "scenario_id": "S04", "question_id": "Q004",
                  "method": method, "status": "completed", "summary": f"Original fixture output for {method}.",
                  "claims": [], "created_at": f"2026-01-0{int(method[-1]) + 1}T00:00:00Z"})
    client = TestClient(importlib.import_module("app.main").app)
    headers = {"X-Evaluator-Key": "fixture-key"}
    original_source_ref = get_json("graded_references_v2", source_ref["storage_id"])
    adopted = client.post(f"/api/evaluations/graded/references/{target_snapshot['identity']['snapshot_id']}/adopt-retrospective-dev",
                          headers=headers, json={"source_snapshot_id": source_snapshot["identity"]["snapshot_id"],
                          "source_reference_version": source_ref["reference_version"], "source_reference_hash": source_ref["reference_hash"],
                          "adoption_reason": "Validated exact S04 DEV input and evidence equivalence."})
    assert adopted.status_code == 200, adopted.text
    adopted_ref = adopted.json()
    assert adopted_ref["provenance"]["reference_adoption"]["status"] == "RETROSPECTIVE_DEV_ONLY"
    assert all(adopted_ref["provenance"]["reference_adoption"]["validation_results"]["checks"].values())
    assert get_json("graded_references_v2", source_ref["storage_id"]) == original_source_ref
    versioned_reference = {k: v for k, v in adopted_ref.items()
                           if k not in ("reference_hash", "storage_id", "created_at")}
    versioned_reference["reference_version"] = adopted_ref["reference_version"] + "-membership-v2"
    ordinary_write = client.put(f"/api/evaluations/graded/references/{target_snapshot['identity']['snapshot_id']}",
                                headers=headers, json=versioned_reference)
    assert ordinary_write.status_code == 200, ordinary_write.text
    assert ordinary_write.json()["reference_version"] == versioned_reference["reference_version"]
    assert get_json("graded_references_v2", source_ref["storage_id"]) == original_source_ref
    assert get_json("graded_references_v2", adopted_ref["storage_id"]) == adopted_ref

    from fastapi import HTTPException
    from app.v2.auto_evaluation import evaluate_saved_run
    class OfflineRateLimitedEvaluator:
        name = "fixture-evaluator"
        calls = 0
        def generate_evaluator(self, prompt, config):
            self.calls += 1
            raise HTTPException(429, detail={"code": "LLM_RATE_LIMITED", "provider": self.name,
                                             "model": "fixture", "failed_stage": "request"})
    fixture_provider = OfflineRateLimitedEvaluator()
    run_id = run_ids["B1"]
    auto_report = evaluate_saved_run(run_id, provider=fixture_provider,
                                    reference_version=adopted_ref["reference_version"], execution_context="DEV")
    assert fixture_provider.calls == 1
    assert auto_report["status"] == auto_report["data_eligibility"] == "RETROSPECTIVE_DEV_ONLY"
    assert auto_report["evaluation_context"] == "DEV" and auto_report["provider_call_count"] == 1
    assert auto_report["reference_adoption_provenance"]["source_reference"]["reference_hash"] == source_ref["reference_hash"]

    rows = client.get("/api/evaluations/graded/workspace/cases?annotator_id=fixture-reviewer", headers=headers).json()["cases"]
    assert {row["run_id"] for row in rows if row["snapshot_id"] == target_snapshot["identity"]["snapshot_id"]
            and row["discovery_status"] == "selectable"} == set(run_ids.values())
    case_path = (f"/api/evaluations/graded/workspace/cases/{run_id}?annotator_id=fixture-reviewer"
                 f"&reference_version={adopted_ref['reference_version']}")
    before = client.get(case_path, headers=headers).json()
    assert before["output"] == f"Original fixture output for B1." and before["reference"] is None
    assert client.post("/api/evaluations/graded/hrr", headers=headers, json={"run_id": run_id, "annotator_id": "fixture-reviewer",
           "rating": 4, "source_output_hash": digest(before["output"]), "independent_rating": True}).status_code == 200
    after = client.get(case_path, headers=headers).json()
    assert after["reference"]["reference_hash"] == adopted_ref["reference_hash"] and len(after["reference"]["expected_facts"]) == 6
    assert after["auto"] is None and len(after["evidence"]) > 0
    draft = {"contract_version": "p04-human-review-workspace-v1", "run_id": run_id, "annotator_id": "fixture-reviewer",
             "snapshot_hash": after["snapshot_hash"], "output_hash": after["output_hash"],
             "reference_version": adopted_ref["reference_version"], "reference_hash": adopted_ref["reference_hash"],
             "annotation": {"claims": [{"claim_id": "HC001", "text": "Fixture claim", "classification": "S"}],
                            "ef_assessments": {"S04-PROPOSED-EF01": {"grade": 0, "omission_confirmed": True}},
                            "notes": {"run": "fixture draft note"}}}
    assert client.put("/api/evaluations/graded/workspace/drafts", headers=headers, json=draft).status_code == 200
    put_json("graded_annotations_v2", "annotation_0000000000000001", {"annotation_id": "annotation_0000000000000001",
             "run_id": run_id, "annotator_id": "fixture-reviewer", "output_hash": after["output_hash"],
             "reference_hash": adopted_ref["reference_hash"], "annotation_status": "complete", "annotation_mode": "strict",
             "submitted_at": "2026-01-01T00:00:00Z"})
    bundle = client.get(f"/api/evaluations/graded/workspace/bundles/{run_id}?annotator_id=fixture-reviewer"
                       f"&reference_version={adopted_ref['reference_version']}", headers=headers).json()
    assert bundle["case"]["run"]["summary"] == before["output"]
    assert bundle["case"]["frozen_reference"]["provenance"] == adopted_ref["provenance"]
    assert bundle["manifest"]["reference_adoption_status"] == "RETROSPECTIVE_DEV_ONLY"
    assert len(bundle["case"]["auto_reports"]) == 1
    assert bundle["case"]["auto_reports"][0]["data_eligibility"] == "RETROSPECTIVE_DEV_ONLY"
    assert bundle["case"]["source_reference"]["reference_hash"] == source_ref["reference_hash"]
    assert bundle["manifest"]["evidence_hash"] == digest(bundle["case"]["evidence"])
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "retrospective-import-store"))
    imported = client.post("/api/evaluations/graded/workspace/bundles/import", headers=headers, json=bundle)
    assert imported.status_code == 200, imported.text
    restored = client.get(case_path, headers=headers).json()
    assert restored["output"] == before["output"] and restored["reference_hash"] == adopted_ref["reference_hash"]
    assert restored["evidence"] == bundle["case"]["evidence"] and restored["auto"] is None
    restored_draft = client.get(f"/api/evaluations/graded/workspace/drafts/{run_id}/fixture-reviewer", headers=headers).json()["draft"]
    assert restored_draft["annotation"]["ef_assessments"]["S04-PROPOSED-EF01"]["omission_confirmed"] is True
    from app.v2.auto_evaluation import _identity, _reference
    from app.v2.analytics import load_snapshot
    saved_run = get_json("runs_v2", run_id)
    saved_snapshot = load_snapshot(saved_run["snapshot_id"])
    eligible = _reference(saved_snapshot, _identity(saved_run, saved_snapshot), adopted_ref["reference_version"], "DEV")
    assert eligible["reference_hash"] == adopted_ref["reference_hash"]
    auto = client.post("/api/evaluations/graded/auto-evaluate", headers=headers,
                       json={"run_id": run_id, "offline": True, "execution_context": "DEV"})
    assert auto.status_code == 422 and "compatible cached reference-blind extraction" in auto.json()["detail"]["message"]


def test_assisted_completion_records_exposure_and_keeps_incomplete_draft_without_hrr(tmp_path, monkeypatch):
    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    version = ref["reference_version"]
    exposure = client.post("/api/evaluations/graded/workspace/assisted/reveal-auto", headers=headers, json={
        "run_id": run["run_id"], "annotator_id": "fixture-reviewer", "reference_version": version,
        "reviewer_confirmed_auto_view": True, "attestation_reason": "Reviewer confirms prior Auto exposure; recorded now."})
    assert exposure.status_code == 200, exposure.text
    exposed = client.get(f"/api/evaluations/graded/workspace/assisted/cases/{run['run_id']}?annotator_id=fixture-reviewer&reference_version={version}", headers=headers)
    assert exposed.status_code == 200, exposed.text
    case = exposed.json()
    assert case["completion_mode"] == "assisted_after_auto"
    assert case["auto"]["evaluation_id"] == "autoeval_0000000000000001"
    assert case["hrr_status"] == "pending" and case["hrr_record"] is None
    annotation = {"protocol_version": "P04-graded-v2", "reference_version": version,
        "annotation_mode": "strict", "annotation_status": "incomplete", "segmentation_complete": False,
        "claim_processing_complete": False, "claims": [], "ef_assessments": {},
        "annotation_provenance": {"source": "human", "completion_mode": "assisted_after_auto",
            "independent_before_auto": False, "source_auto_evaluation_id": case["auto"]["evaluation_id"],
            "reviewer_id": "fixture-reviewer"}}
    draft = client.put("/api/evaluations/graded/workspace/drafts", headers=headers, json={
        "run_id": run["run_id"], "annotator_id": "fixture-reviewer", "snapshot_hash": snapshot["provenance"]["snapshot_hash"],
        "output_hash": digest(run["summary"]), "reference_version": version, "reference_hash": ref["reference_hash"],
        "annotation": annotation, "completion_mode": "assisted_after_auto",
        "source_auto_evaluation_id": case["auto"]["evaluation_id"], "reviewer_confirmed_auto_view": True,
        "completion_reason": "Preparing an incomplete review draft."})
    assert draft.status_code == 200, draft.text
    assert draft.json()["annotation"]["annotation_status"] == "incomplete"
    assert draft.json()["annotation"]["claims"] == [] and draft.json()["annotation"]["ef_assessments"] == {}
    accepted = dict(annotation)
    accepted.update(segmentation_complete=False, claim_processing_complete=False,
        claims=[{"claim_id": "A1", "text": "Sales were 10 GBP.", "start": 0, "end": 18,
            "classification": "S", "factual_status": "factual", "quantitative": None,
            "numerical_status": None, "scope_status": "IN", "citation_review_status": "unassessed",
            "citation_checks": [], "citations": [], "assisted_provenance": {"accepted": True,
                "label_source": "auto", "parent_proposal_id": "auto-claim-1", "reviewer_id": "fixture-reviewer",
                "review_reason": "Accepted proposal in the fixture."}}],
        ef_assessments={"EF01": {"grade": 3, "claim_ids": ["A1"], "reason": "Accepted after fixture review.",
            "status": "complete", "provenance": {"source": "auto", "parent_proposal_id": "auto-ef-1",
                "reviewer_id": "fixture-reviewer", "review_reason": "Accepted proposal in the fixture."},
            "supporting_spans": [], "unresolved_issues": [], "omission_confirmed": None}})
    accepted["annotation_provenance"] = {**annotation["annotation_provenance"],
        "completion_reason": "Fixture accepts one Auto proposal.", "source_auto_evaluation_id": case["auto"]["evaluation_id"]}
    accepted.update(run_id=run["run_id"], annotator_id="fixture-reviewer", workspace_contract_version="p04-human-review-workspace-v1",
        source_summary=run["summary"], question_relevance=None, clarity=None, excluded_claims=[], qualification_assessments={})
    submitted = client.post("/api/evaluations/graded/workspace/submit", headers=headers, json=accepted)
    assert submitted.status_code == 200, submitted.text
    scored = submitted.json()
    assert scored["score"]["metrics"]["GC"]["value"] == 1.0
    assert scored["score"]["metrics"]["HRR"]["status"] == "pending"
    assert scored["annotation_provenance"]["independent_before_auto"] is False


@pytest.mark.parametrize("method", ["B1", "B2", "B3"])
def test_assisted_manual_claim_provenance_survives_draft_reload_and_submit(tmp_path, monkeypatch, method):
    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    run["method"] = method
    put_json("runs_v2", run["run_id"], run)
    version = ref["reference_version"]
    exposure = client.post("/api/evaluations/graded/workspace/assisted/reveal-auto", headers=headers, json={
        "run_id": run["run_id"], "annotator_id": "fixture-reviewer", "reference_version": version,
        "reviewer_confirmed_auto_view": True, "attestation_reason": "Reviewed saved Auto report."})
    assert exposure.status_code == 200, exposure.text
    case = client.get(f"/api/evaluations/graded/workspace/assisted/cases/{run['run_id']}?annotator_id=fixture-reviewer&reference_version={version}", headers=headers).json()
    text = "Sales were 10 GBP."
    annotation = {"protocol_version": "P04-graded-v2", "workspace_contract_version": "p04-human-review-workspace-v1",
        "reference_version": version, "run_id": run["run_id"], "annotator_id": "fixture-reviewer",
        "annotation_mode": "strict", "annotation_status": "incomplete", "segmentation_complete": False,
        "claim_processing_complete": False,
        "claims": [{"claim_id": "HC001", "text": text, "start": 0, "end": len(text), "factual_status": "factual",
            "classification": "S", "quantitative": True, "numerical_status": "correct", "scope_status": "IN",
                "citation_review_status": "assessed", "citation_checks": [{"citation_id": "VIEW01", "supports_claim": True}], "citations": ["VIEW01"],
            "assisted_provenance": {"accepted": True, "label_source": "human_added", "parent_proposal_id": None,
                "reviewer_id": "fixture-reviewer", "review_reason": "Added manually from selected exact output span."}}],
        "excluded_claims": [], "ef_assessments": {"EF01": {"grade": 3, "claim_ids": ["HC001"],
            "reason": "The reviewed claim fully supports the required fact.", "notes": "", "status": "complete",
            "provenance": {"source": "human_added", "reviewer_id": "fixture-reviewer", "review_reason": "Reviewed manually."},
            "supporting_spans": [], "unresolved_issues": [], "omission_confirmed": None}},
        "qualification_assessments": {}, "question_relevance": 2, "clarity": 1, "concision": {}, "style_preference": {},
        "repetition_notes": [], "unresolved_issues": [], "source_summary": run["summary"], "notes": {},
        "annotation_provenance": {"source": "human", "completion_mode": "assisted_after_auto", "independent_before_auto": False,
            "source_auto_evaluation_id": case["auto"]["evaluation_id"], "reviewer_id": "fixture-reviewer",
            "completion_reason": "Reviewed and completed the assisted annotation."}}
    draft_body = {"contract_version": "p04-human-review-workspace-v1", "run_id": run["run_id"],
        "annotator_id": "fixture-reviewer", "snapshot_hash": snapshot["provenance"]["snapshot_hash"],
        "output_hash": digest(run["summary"]), "reference_version": version, "reference_hash": ref["reference_hash"],
        "annotation": annotation, "completion_mode": "assisted_after_auto", "source_auto_evaluation_id": case["auto"]["evaluation_id"],
        "reviewer_confirmed_auto_view": True, "completion_reason": "Reviewed and completed the assisted annotation."}
    saved = client.put("/api/evaluations/graded/workspace/drafts", headers=headers, json=draft_body)
    assert saved.status_code == 200, saved.text
    reloaded = client.get(f"/api/evaluations/graded/workspace/drafts/{run['run_id']}/fixture-reviewer?reference_version={version}", headers=headers)
    restored = reloaded.json()["draft"]["annotation"]
    assert restored["claims"][0]["assisted_provenance"] == annotation["claims"][0]["assisted_provenance"]
    assert restored["claims"][0]["citations"] == ["VIEW01"]
    assert restored["ef_assessments"]["EF01"]["grade"] == 3
    restored.update(annotation_status="complete", segmentation_complete=True, claim_processing_complete=True)
    submitted = client.post("/api/evaluations/graded/workspace/submit", headers=headers, json=restored)
    assert submitted.status_code == 200, submitted.text


def test_draft_lookup_uses_latest_update_within_exact_case_identity(tmp_path, monkeypatch):
    client, headers, ref, run, snapshot = _fixture(tmp_path, monkeypatch)
    common = {"run_id": run["run_id"], "annotator_id": "fixture-reviewer",
        "snapshot_hash": snapshot["provenance"]["snapshot_hash"], "output_hash": digest(run["summary"]),
        "reference_version": ref["reference_version"], "reference_hash": ref["reference_hash"],
        "completion_mode": "assisted_after_auto", "annotation": {"claims": []}}
    put_json("graded_drafts_v2", "gradedraft_0000000000000001", {**common,
        "draft_id": "gradedraft_0000000000000001", "revision": 9, "updated_at": "2026-11-23T12:00:00+00:00"})
    put_json("graded_drafts_v2", "gradedraft_0000000000000002", {**common,
        "draft_id": "gradedraft_0000000000000002", "revision": 2, "updated_at": "2026-11-24T12:00:00+00:00"})
    put_json("graded_drafts_v2", "gradedraft_0000000000000003", {**common,
        "draft_id": "gradedraft_0000000000000003", "revision": 20, "output_hash": "different-output",
        "updated_at": "2026-11-25T12:00:00+00:00"})
    response = client.get(f"/api/evaluations/graded/workspace/drafts/{run['run_id']}/fixture-reviewer?reference_version={ref['reference_version']}", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["draft"]["draft_id"] == "gradedraft_0000000000000002"
