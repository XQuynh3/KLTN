"""Clearly labelled deterministic fixtures for Auto evaluation plumbing, not pilot labels."""
import importlib
import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.providers.base import ProviderResult
from app.storage import get_json, list_json, new_id, put_json
from app.v2 import auto_evaluation
from app.v2.auto_evaluation import _annotation, _validate_response, evaluate_batch, evaluate_saved_run
from app.v2.graded_evaluation import GradedEvaluationError, score_evaluation


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("GENERATION_PROVIDER", "mock")
    monkeypatch.setenv("EVALUATOR_API_KEY", "fixture-secret")
    return TestClient(importlib.import_module("app.main").app)


class FixtureEvaluator:
    name = "fixture-evaluator"
    def __init__(self, *, miss_extraction=False, invalid_span=False):
        self.calls = 0; self.miss_extraction = miss_extraction; self.invalid_span = invalid_span

    def generate_evaluator(self, prompt, config):
        self.calls += 1
        if prompt.startswith(auto_evaluation.auto_pilot.EXTRACTION_PROMPT):
            payload = json.loads(prompt.split("INPUT JSON: ", 1)[1])
            summary = payload["summary"]
            claims = [] if self.miss_extraction else [{"quote": summary, "start": 0, "end": len(summary),
                "kpi": "KPI01", "entity": None, "period": None, "filters": {}, "aggregation": "sum",
                "unit": "GBP", "number": None, "number_text": None, "numeric_kind": None, "rank": None,
                "direction": None, "citations": []}]
            raw = json.dumps({"claims": claims})
        else:
            payload = json.loads(prompt.split("EVALUATION INPUT JSON:\n", 1)[1])
            summary = payload["summary"]
            facts = payload["expected_facts"]
            claim_ids = [x["claim_id"] for x in payload["extracted_and_verified_claims"]]
            if self.miss_extraction:
                claim_ids = ["AR001"]
            ef = {}
            for fact in facts:
                ef[fact["fact_id"]] = {"grade": 2 if claim_ids or self.miss_extraction else 0,
                    "status": "complete", "claim_ids": claim_ids[:1],
                    "supporting_spans": [{"start": 0, "end": len(summary),
                                          "text": summary if not self.invalid_span else "invented " + summary}],
                    "reason": "Fixture only: deterministic contract plumbing.", "evidence_refs": [],
                    "omission_confirmed": False, "unresolved_issues": []}
            recovered = ([{"claim_id": "AR001", "quote": summary, "start": 0, "end": len(summary),
                           "kpi": None, "entity": None, "period": None, "filters": {}, "aggregation": None,
                           "unit": None, "number": None, "number_text": None, "numeric_kind": None,
                           "rank": None, "direction": None, "citations": []}] if self.miss_extraction else [])
            raw = json.dumps({"ef_assessments": ef, "recovered_claims": recovered, "claim_assessments": [
                {"claim_id": cid, "factual_status": "factual", "classification": "U", "quantitative": False,
                 "numerical_status": "unassessed", "scope_status": "IN", "citation_review_status": "assessed",
                 "citation_checks": [{"citation_id": citation_id, "supports_claim": False} for citation_id in
                                     payload.get("attached_citations_by_claim", {}).get(cid, [])],
                 "status": "complete", "reason": "Fixture", "unresolved_issues": []}
                for cid in claim_ids], "qualification_assessments": {}, "question_relevance": 3, "clarity": 2,
                "segmentation_complete": True, "segmentation_unresolved_issues": [],
                "judgment_status": "complete", "unresolved_issues": []})
        return ProviderResult(self.name, "fixture-v1", raw, [], raw, config, {"total_tokens": 0}, "stop")


def _claim_record(status="NEEDS_REVIEW", *, claim_id="AC001", quote="Sales were 10.", number=10, citations=None, evidence=None):
    return {"claim_id": claim_id, "quote": quote, "status": status, "evidence": evidence or [{"view_ref": "VIEW01"}],
            "span": {"resolved": {"start": 0, "end": len(quote)}}, "extraction":
            {"number": number, "numeric_kind": "value" if number is not None else None, "kpi": "KPI01",
             "entity": None, "period": {"start": "2011-03-01", "end": "2011-03-31"}, "filters": {},
             "unit": "GBP", "rank": None, "direction": None, "aggregation": "sum", "citations": citations or []}}


def _semantic(claim_id="AC001", *, classification="S", grade=2, numerical_status="correct",
              attached=(), supports=True, factual_status="factual", status="complete", unresolved=None):
    return {"ef_assessments": {"EF_FIXTURE": {"grade": grade, "status": "complete", "claim_ids": [claim_id],
        "supporting_spans": [{"start": 0, "end": len("Sales were 10."), "text": "Sales were 10."}],
        "reason": "Fixture anchor adjudication", "evidence_refs": [], "omission_confirmed": False, "unresolved_issues": []},
        "EF_FIXTURE_2": {"grade": 2, "status": "complete", "claim_ids": [claim_id],
        "supporting_spans": [{"start": 0, "end": len("Sales were 10."), "text": "Sales were 10."}],
        "reason": "Fixture anchor adjudication", "evidence_refs": [], "omission_confirmed": False, "unresolved_issues": []}},
        "claim_assessments": [{"claim_id": claim_id, "factual_status": factual_status, "classification": classification,
          "quantitative": True, "numerical_status": numerical_status, "scope_status": "IN", "citation_review_status": "assessed",
          "citation_checks": [{"citation_id": c, "supports_claim": supports} for c in attached],
          "status": status, "reason": "Fixture deterministic reconciliation", "unresolved_issues": unresolved or [],
          "exclusion_reason": "" if factual_status == "factual" else "Fixture exclusion",
          "canonical_claim_id": None}], "qualification_assessments": {}, "question_relevance": 3, "clarity": 2,
        "segmentation_complete": True, "segmentation_unresolved_issues": [], "judgment_status": "complete", "unresolved_issues": []}


def _validate_fixture(raw, claims, *, citation_policy="none", attached=(), trusted=("VIEW01",)):
    reference = {"protocol_version": "P04-graded-v2", "reference_version": "fixture-v1", "citation_policy": citation_policy,
        "reference_status": "FROZEN", "expected_facts": [
            {"fact_id": f"EF_FIXTURE{i}", "statement": "fixture", "weight": 1, "weight_reason": "fixture",
            "anchors": {"0": "absent", "1": "limited", "2": "mostly", "3": "complete"},
             "kpi_id": "KPI01", "evidence_refs": []}
            for i in ("", "_2")], "required_qualifications": []}
    payload = {"trusted_evidence_inventory": list(trusted), "attached_citations_by_claim": {c["claim_id"]: list(attached) for c in claims}}
    run = {"generation_input": {}, "operation_history": []}
    summary = "Sales were 10."
    response = _validate_response(json.dumps(raw), payload, summary, claims, reference, run)
    report = {"raw_summary": summary, "claims": claims, "trusted_evidence_ids": list(trusted),
              "accounting": {}, "execution_status": "completed"}
    annotation = _annotation(report, reference, response, run)
    return reference, response, annotation


def _make_saved_run(client, sid="S01"):
    upload = client.post("/api/datasets/upload", files={"file": ("auto.csv",
        "Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
        "1,A,Alpha,2,2011-03-01,2,1,UK\n2,B,Beta,3,2011-03-02,3,2,France\n", "text/csv")})
    assert upload.status_code == 200, upload.text
    from app.v2.catalogue import SPECS
    spec = next(item for item in SPECS if item["scenario_id"] == sid)
    snap_response = client.post("/api/analytics", json={"dataset_id": upload.json()["dataset_id"], "generation_scenario": spec})
    assert snap_response.status_code == 200, snap_response.text
    snap = snap_response.json()["analytical_snapshot"]; ident = snap["identity"]
    ref = {"protocol_version": "P04-graded-v2", "reference_version": f"fixture-{sid}-v1", "scenario_id": sid,
        "snapshot_id": ident["snapshot_id"], "dataset_hash": ident["dataset_hash"], "question_id": ident["question_id"],
        "citation_policy": "none", "expected_facts": [
            {"fact_id": "EF_FIXTURE", "statement": "Fixture expected meaning one",
             "weight": 2, "weight_reason": "Test-only equal-weight arithmetic fixture", "anchors":
             {"0": "Absent", "1": "Limited", "2": "Mostly present", "3": "Complete"}, "evidence_refs": []},
            {"fact_id": "EF_FIXTURE_2", "statement": "Fixture expected meaning two",
             "weight": 2, "weight_reason": "Test-only equal-weight arithmetic fixture", "anchors":
             {"0": "Absent", "1": "Limited", "2": "Mostly present", "3": "Complete"}, "evidence_refs": []}],
        "required_qualifications": [], "reference_status": "PENDING", "split": "DEV", "provenance": {"kind": "test_fixture"}}
    auth = {"X-Evaluator-Key": "fixture-secret"}
    saved = client.put(f"/api/evaluations/graded/references/{ident['snapshot_id']}", json=ref, headers=auth)
    assert saved.status_code == 200, saved.text
    ref["reference_status"] = "FROZEN"
    frozen = client.put(f"/api/evaluations/graded/references/{ident['snapshot_id']}", json=ref, headers=auth)
    assert frozen.status_code == 200, frozen.text
    run = client.post("/api/summaries/generate", json={"snapshot_id": ident["snapshot_id"], "method": "B1"})
    assert run.status_code == 200, run.text
    return run.json()["run_id"], auth


@pytest.mark.parametrize("scenario_id", ["S01", "S02", "S03", "S04", "S05"])
def test_five_scenario_families_auto_pipeline_fixture(client, monkeypatch, scenario_id):
    run_id, _ = _make_saved_run(client, scenario_id)
    evaluator = FixtureEvaluator()
    report = evaluate_saved_run(run_id, provider=evaluator)
    assert report["source_identity"]["scenario_id"] == scenario_id
    assert report["human_validation_status"] == "NOT_VALIDATED_AGAINST_HUMANS"
    assert report["ef_assessments"]["EF_FIXTURE"]["provenance"]["source"] == "auto"
    assert report["score"]["metrics"]["GC"]["value"] == pytest.approx(2 / 3)
    assert report["score"]["metrics"]["IWC"]["numerator"] == 8
    assert report["score"]["metrics"]["IWC"]["denominator"] == 12
    assert report["score"]["metrics"]["GC"]["value"] == report["score"]["metrics"]["IWC"]["value"]
    with pytest.raises(GradedEvaluationError, match="independent human"):
        reference = next(r for r in list_json("graded_references_v2") if r["reference_version"] == report["reference_version"])
        score_evaluation(reference, report["auto_assessment"])


def test_null_optional_request_audit_response_does_not_abort_saved_evaluation(client):
    run_id, _ = _make_saved_run(client)

    class NullResponseAuditEvaluator(FixtureEvaluator):
        def generate_evaluator(self, prompt, config):
            result = super().generate_evaluator(prompt, config)
            # The model response itself is valid; adapter audit metadata is
            # optional and this older/partial adapter envelope lacks response.
            return replace(result, usage=None, request_audit={"response": None})

    report = evaluate_saved_run(run_id, provider=NullResponseAuditEvaluator())
    assert report["execution_status"] == "completed"
    assert report["request_ledger"]["fresh_resources"]["usage_status"] == "unknown"
    assert report["request_ledger"]["fresh_resources"]["prompt_tokens"] is None
    assert all(item["request_audit"] == {"response": None} for item in report["request_ledger"]["requests"])


def test_null_resolved_claim_span_is_not_dereferenced_as_a_mapping():
    from app.v2.auto_evaluation import _resolved_claim_span

    assert _resolved_claim_span({"span": {"status": "QUOTE_ABSENT", "resolved": None}}) == {}
    assert _resolved_claim_span({"span": None}) == {}


def test_exact_saved_extraction_capture_is_reused_on_resume_without_reextracting(client):
    from app.v2 import auto_pilot
    run_id, _ = _make_saved_run(client)
    run = get_json("runs_v2", run_id)
    snapshot = get_json("snapshots_v2", run["snapshot_id"])
    extraction_provider = FixtureEvaluator()
    auto_pilot._extract(run["summary"], snapshot.get("generation_scenario", {}).get("question"),
                        snapshot.get("frozen_scope"), extraction_provider, run_id=run_id)
    assert extraction_provider.calls == 1

    judgment_provider = FixtureEvaluator()
    report = evaluate_saved_run(run_id, provider=judgment_provider)
    assert judgment_provider.calls == 1
    assert report["cache_provenance"]["extraction"] == "REPLAY_SOURCE_RESPONSE"
    assert report["cache_provenance"]["extraction_response_capture_id"]
    extraction_trace = next(x for x in report["request_ledger"]["requests"]
                            if x["stage"] == "auto_claim_extraction")
    assert extraction_trace["execution_disposition"] == "reused"
    assert extraction_trace["fresh_http_attempts"] == 0
    assert extraction_trace["original_usage"] == extraction_trace["usage"]


def test_missed_extraction_does_not_auto_confirm_omission(client):
    run_id, _ = _make_saved_run(client)
    report = evaluate_saved_run(run_id, provider=FixtureEvaluator(miss_extraction=True))
    assert len(report["claims"]) == 1
    assert report["claims"][0]["claim_source"] == "semantic_recovery_reverified_against_snapshot"
    assert report["accounting"]["claims_recovered"] == 1
    # The recovery is explicit and re-verified; it was not treated as raw extraction.
    assert report["ef_assessments"]["EF_FIXTURE"]["grade"] == 2
    assert report["ef_assessments"]["EF_FIXTURE_2"]["grade"] == 2
    assert report["score"]["metrics"]["GC"]["status"] == "complete"
    assert report["score"]["metrics"]["GC"]["value"] == pytest.approx(2 / 3)


def test_successful_generation_schedules_exact_saved_run_after_persistence(client):
    run_id, auth = _make_saved_run(client)
    run = get_json("runs_v2", run_id)
    jobs = [job for job in list_json("auto_evaluation_jobs_v2") if job.get("run_id") == run_id]
    reports = [report for report in list_json("auto_evaluations_v2") if report.get("run_id") == run_id
               and report.get("auto_evaluation_version") == auto_evaluation.AUTO_REPORT_VERSION]
    assert run["status"] == "completed"
    assert len(jobs) == len(reports) == 1
    assert jobs[0]["output_hash"] == auto_evaluation.digest(run["summary"])
    assert jobs[0]["snapshot_id"] == run["snapshot_id"] and jobs[0]["evaluation_id"] == reports[0]["evaluation_id"]
    assert jobs[0]["status"] == "partial" and reports[0]["provider_call_count"] == 0
    before = len(list_json("auto_evaluations_v2"))
    client.get("/api/evaluations/graded/workspace/cases?annotator_id=reader", headers=auth)
    client.get(f"/api/evaluations/graded/workspace/cases/{run_id}?annotator_id=reader", headers=auth)
    assert len(list_json("auto_evaluations_v2")) == before
    assert client.get(f"/api/evaluations/graded/auto-evaluations/{reports[0]['evaluation_id']}?annotator_id=reader", headers=auth).status_code == 404


def test_recovered_claim_offline_replay_preserves_identity_cache_and_report(client):
    run_id, _ = _make_saved_run(client)
    provider = FixtureEvaluator(miss_extraction=True)
    original = evaluate_saved_run(run_id, provider=provider)
    original_id = original["evaluation_id"]
    original_ids = [c["claim_id"] for c in original["claims"]]
    original_gc = original["score"]["metrics"]["GC"]
    stored_before = get_json("auto_evaluations_v2", original_id)
    calls_before = provider.calls
    replay = evaluate_saved_run(run_id, offline=True, reference_version=original["reference_version"])
    stored_after = get_json("auto_evaluations_v2", original_id)
    assert original_ids == ["AR001"]
    assert (original_gc["numerator"], original_gc["denominator"], original_gc["value"]) == (4, 6, pytest.approx(2 / 3))
    assert [c["claim_id"] for c in replay["claims"]] == original_ids
    assert replay["score"]["metrics"]["GC"] == original_gc
    assert replay["cache_provenance"]["extraction"] == "compatible_saved_extraction"
    assert replay["cache_provenance"]["judgment"] == "HIT"
    assert replay["cache_provenance"]["input_hash"] == original["cache_provenance"]["input_hash"]
    assert replay["provider_call_count"] == 0 and provider.calls == calls_before
    assert replay["raw_judgment_response"] == original["raw_judgment_response"]
    assert stored_after == stored_before
    traces = original["request_ledger"]["requests"]
    assert [x["stage"] for x in traces] == [
        "auto_claim_extraction", "auto_semantic_ef_qualification_citation_judgment"]
    assert all(x.get("prompt") and x.get("request_input") and x.get("raw_response") for x in traces)
    assert traces[0]["request_input"]["summary"] == original["raw_summary"]
    assert traces[1]["reference_identity"]["reference_hash"] == original["reference_identity"]["reference_hash"]
    assert original["request_ledger"]["fresh_resources"]["logical_calls"] == sum(
        x["fresh_logical_calls"] or 0 for x in traces)
    assert replay["request_ledger"]["fresh_resources"]["logical_calls"] == 0
    assert set(replay["request_ledger"]["reused_resources"]["stages"]) == {
        "auto_claim_extraction", "auto_semantic_ef_qualification_citation_judgment"}
    assert all(x["request_audit"] is None and x["adapter_request_audit_status"] == "unavailable_from_provider_adapter"
               for x in traces)
    assert original["score_detail"]["metrics"]["GC"]["calculation"]["numerator"] == original_gc["numerator"]


def test_fabricated_span_rejected_and_ef_stays_incomplete(client):
    run_id, _ = _make_saved_run(client)
    report = evaluate_saved_run(run_id, provider=FixtureEvaluator(invalid_span=True))
    assert report["ef_assessments"]["EF_FIXTURE"]["grade"] is None
    assert report["score"]["metrics"]["GC"]["status"] == "incomplete"


def test_extraction_failure_blocks_judgment_call(client):
    from fastapi import HTTPException

    run_id, _ = _make_saved_run(client)
    class RateLimitedExtraction:
        name = "fixture-provider"
        calls = 0
        def generate_evaluator(self, prompt, config):
            self.calls += 1
            raise HTTPException(429, detail={"code": "LLM_RATE_LIMITED", "provider": self.name,
                                             "model": "fixture", "failed_stage": "request"})

    provider = RateLimitedExtraction()
    report = evaluate_saved_run(run_id, provider=provider)
    assert provider.calls == 1
    assert report["evaluator_log"]["error"]["code"] == "LLM_RATE_LIMITED"
    assert report["auto_judgment_log"]["cache_status"] == "SKIPPED_EXTRACTION_BLOCKED"
    assert report["auto_judgment_log"]["provider_calls"] == 0
    assert report["auto_judgment_log"]["http_attempts"] == 0
    assert report["provider_call_count"] == 1


def test_unknown_ef_id_is_rejected_and_does_not_get_scored(client):
    run_id, _ = _make_saved_run(client)
    class UnknownEF(FixtureEvaluator):
        def generate_evaluator(self, prompt, config):
            result = super().generate_evaluator(prompt, config)
            if not prompt.startswith(auto_evaluation.auto_pilot.EXTRACTION_PROMPT):
                payload = json.loads(result.raw_output)
                payload["ef_assessments"]["EF_NOT_IN_REFERENCE"] = {"grade": 3}
                raw = json.dumps(payload)
                return ProviderResult(result.provider, result.model, raw, [], raw, config, {"total_tokens": 17},
                                      result.finish_reason, {"actual_http_attempts": 1, "elapsed_ms": 38})
            return result
    report = evaluate_saved_run(run_id, provider=UnknownEF())
    assert report["auto_judgment"]["judgment_status"] == "incomplete"
    assert report["auto_judgment"]["validation_diagnostics"][0]["location"] == ["ef_assessments", "EF_NOT_IN_REFERENCE"]
    assert report["raw_judgment_response"]
    assert report["auto_judgment_log"]["model"] == "fixture-v1"
    assert report["auto_judgment_log"]["usage"] == {"total_tokens": 17}
    assert report["auto_judgment_log"]["request_timing"]["elapsed_ms"] == 38
    assert report["auto_judgment_log"]["http_attempts"] == 1
    cached_response = next(item for item in list_json("auto_eval_cache_v2")
                           if item.get("cache_key") == report["cache_provenance"]["cache_key"])
    assert cached_response["raw_response"] == report["raw_judgment_response"]
    assert cached_response["evaluator_log"]["model"] == "fixture-v1"
    assert cached_response["evaluator_log"]["usage"] == {"total_tokens": 17}
    assert cached_response["evaluator_log"].get("error") is None
    assert report["auto_judgment"]["validation_diagnostics"][0]["code"] == "UNKNOWN_EF_ID"
    assert report["score"]["metrics"]["GC"]["status"] == "complete"


def test_judgment_transport_failure_retains_structured_provider_details(client):
    from fastapi import HTTPException

    run_id, _ = _make_saved_run(client)
    class JudgmentTransportFailure(FixtureEvaluator):
        def generate_evaluator(self, prompt, config):
            if prompt.startswith(auto_evaluation.auto_pilot.EXTRACTION_PROMPT):
                return super().generate_evaluator(prompt, config)
            self.calls += 1
            raise HTTPException(502, detail={"code": "LLM_CONNECTION_FAILED", "provider": self.name,
                "model": "fixture-v1", "failed_stage": "transport", "http_attempts": 1,
                "request_timing": {"actual_http_attempts": 1, "elapsed_ms": 420},
                "message": "fixture connection failure"})

    provider = JudgmentTransportFailure()
    report = evaluate_saved_run(run_id, provider=provider)
    error = report["auto_judgment_log"]["error"]
    assert error["failed_stage"] == "transport" and error["code"] == "LLM_CONNECTION_FAILED"
    assert error["service_status_code"] == 502
    assert error["provider_status_code"] is None
    assert report["auto_judgment_log"]["provider_call_invocations"] == 1
    assert report["auto_judgment_log"]["http_attempts"] == 1
    assert report["auto_judgment_log"]["request_timing"]["elapsed_ms"] == 420
    assert report["auto_judgment_log"]["model"] == "fixture-v1"


def test_judgment_response_parse_failure_is_separate_from_validation(client):
    run_id, _ = _make_saved_run(client)
    class MalformedJudgment(FixtureEvaluator):
        def generate_evaluator(self, prompt, config):
            if prompt.startswith(auto_evaluation.auto_pilot.EXTRACTION_PROMPT):
                return super().generate_evaluator(prompt, config)
            self.calls += 1
            return ProviderResult(self.name, "fixture-v1", "{", [], "{", config,
                                  {"total_tokens": 9}, "stop", {"actual_http_attempts": 1, "elapsed_ms": 22})

    report = evaluate_saved_run(run_id, provider=MalformedJudgment())
    error = report["auto_judgment_log"]["error"]
    assert error["failed_stage"] == "response_parsing"
    assert error["validation_errors"][0]["line"] == 1
    assert report["raw_judgment_response"] == "{"
    assert report["auto_judgment_log"]["usage"] == {"total_tokens": 9}
    assert report["auto_judgment_log"]["request_timing"]["elapsed_ms"] == 22


def test_judgment_local_preparation_failure_makes_no_provider_attempt(client, monkeypatch):
    run_id, _ = _make_saved_run(client)
    provider = FixtureEvaluator()
    def fail_preparation(_payload):
        raise TypeError("fixture local prompt serialization failure")
    monkeypatch.setattr(auto_evaluation, "_prepare_judgment_prompt", fail_preparation)
    report = evaluate_saved_run(run_id, provider=provider)
    error = report["auto_judgment_log"]["error"]
    assert error["failed_stage"] == "request_preparation"
    assert error["message"] == "fixture local prompt serialization failure"
    assert report["auto_judgment_log"]["provider_call_invocations"] == 0
    assert report["auto_judgment_log"]["http_attempts"] == 0
    assert provider.calls == 1  # extraction only; judgment transport was never invoked


def test_exact_unique_string_supporting_span_is_resolved_without_weakening_offsets():
    raw = _semantic()
    raw["ef_assessments"]["EF_FIXTURE"]["supporting_spans"] = ["Sales were 10."]
    reference, judgment, _ = _validate_fixture(raw, [_claim_record()])
    assert judgment["ef_assessments"]["EF_FIXTURE"]["supporting_spans"] == [
        {"start": 0, "end": 14, "text": "Sales were 10."}]


def test_supporting_span_with_exact_unique_quote_reconciles_stale_offsets_auditably():
    quote = "1. **United Kingdom**: **GBP 10.00**"
    summary = "Header:\n" + quote + "\nNext line."
    proposed = {"start": 0, "end": len(quote), "text": quote}
    spans = auto_evaluation._validated_supporting_spans([proposed], summary, "EF_FIXTURE")
    start = summary.index(quote)
    assert spans == [{"start": start, "end": start + len(quote), "text": quote,
                     "resolution": "unique_exact_quote_offsets_corrected",
                     "model_reported": {"start": 0, "end": len(quote)}}]
    assert proposed == {"start": 0, "end": len(quote), "text": quote}


def test_ambiguous_string_supporting_span_is_rejected_with_field_path():
    with pytest.raises(auto_evaluation.JudgmentValidationError) as exc:
        auto_evaluation._validated_supporting_spans(["repeated"], "repeated text repeated", "EF_FIXTURE")
    assert exc.value.location == ["ef_assessments", "EF_FIXTURE", "supporting_spans", 0]


def test_malformed_nonempty_citation_check_is_unresolved_without_aborting_judgment():
    claim = _claim_record("SUPPORTED", citations=[])
    raw = _semantic(attached=())
    raw["claim_assessments"][0]["citation_checks"] = [
        {"supports_claim": True, "reason": "model supplied no citation identity"}]
    _, judgment, annotation = _validate_fixture(raw, [claim])
    final = annotation["claims"][0]
    assert final["status"] == "incomplete"
    assert final["classification"] is None
    assert final["citation_review_status"] == "unassessed"
    assert any(item["code"] == "INVALID_CITATION_DECISION"
               and item["claim_id"] == "AC001" for item in judgment["validation_diagnostics"])
    assert judgment["claim_assessments"][0]["citation_checks"] == raw["claim_assessments"][0]["citation_checks"]


def test_semantic_supported_proposal_cannot_override_source_extraction_error():
    claim = _claim_record("EXTRACTION_ERROR")
    claim["reason"] = "Compound numeric expressions are not anchored in this quote."
    _, judgment, annotation = _validate_fixture(_semantic(classification="S"), [claim])
    final = annotation["claims"][0]
    assert final["factual_status"] == "factual"
    assert final["classification"] is None
    assert final["quantitative"] is True
    assert final["numerical_status"] == "unassessed"
    assert final["status"] == "incomplete"
    assert final["reason"] == claim["reason"]
    assert judgment["claim_assessments"][0]["model_proposal"]["classification"] == "S"
    assert "failed_source_extraction_preserved_as_unresolved" in {
        item["resolution"] for item in judgment["semantic_conflicts"]}


def test_boolean_grade_is_rejected_as_an_auto_judgment(client):
    run_id, _ = _make_saved_run(client)
    class BooleanGrade(FixtureEvaluator):
        def generate_evaluator(self, prompt, config):
            result = super().generate_evaluator(prompt, config)
            if not prompt.startswith(auto_evaluation.auto_pilot.EXTRACTION_PROMPT):
                payload = json.loads(result.raw_output)
                payload["ef_assessments"]["EF_FIXTURE"]["grade"] = True
                raw = json.dumps(payload)
                return ProviderResult(result.provider, result.model, raw, [], raw, config, result.usage, result.finish_reason)
            return result
    report = evaluate_saved_run(run_id, provider=BooleanGrade())
    assert report["auto_judgment"]["ef_assessments"]["EF_FIXTURE"]["status"] == "incomplete"
    assert report["auto_judgment"]["validation_diagnostics"][0]["location"] == ["ef_assessments", "EF_FIXTURE", "grade"]
    assert report["score"]["metrics"]["GC"]["status"] == "incomplete"


def test_numeric_grade_two_policy_uses_verified_percentage_and_absolute_alternatives():
    """Exercise verifier records -> Auto policy validation -> actual score."""
    from copy import deepcopy

    def evaluate(proposed, *, kind="percentage", partial=True, supported=False):
        refs = ["VIEW01"]
        row = {"percentage_change": 37.050354209710164, "comparison_value": 1000.0,
               "absolute_change": 370.50354209710164}
        def record(cid, number, status):
            return {"claim_id": cid, "quote": f"claim {cid}", "status": status,
                    "span": {"resolved": {"start": 0 if cid == "AC001" else 11,
                                             "end": 10 if cid == "AC001" else 21}},
                    "extraction": {"number": number, "number_text": str(number), "numeric_kind": kind,
                                   "kpi": "KPI01", "unit": "%" if kind == "percentage" else "GBP"},
                    "evidence": [{"table_ref": "VIEW01", "reference_row": deepcopy(row)}]}
        claims = [record("AC001", 37.050354209710164, "SUPPORTED")] if supported else []
        claims.append(record("AC002" if supported else "AC001", proposed, "CONTRADICTED"))
        ids = [c["claim_id"] for c in claims]
        reference = {"protocol_version": "P04-graded-v2", "reference_version": "policy-fixture-v1",
            "reference_status": "FROZEN", "citation_policy": "none", "required_qualifications": [],
            "expected_facts": [{"fact_id": "EF1", "statement": "change magnitude", "weight": 1,
                "weight_reason": "fixture", "anchors": {"0": "wrong", "1": "unused", "2": "limited", "3": "exact"},
                "allowed_grades": [0, 2, 3], "evidence_refs": refs,
                "numeric_policy": {"accepted_representations": ["percentage", "absolute change"],
                    "precision_rule": "Decimal ROUND_HALF_UP at expressed precision", "allowed_grades": [0, 2, 3],
                    "numeric_error_partial_credit_enabled": partial, "threshold": 1.0 if partial else None,
                    "threshold_units": "percentage_points" if partial else None, "rationale": "fixture",
                    "boundary_examples": []}}]}
        ef_claim_ids = ids + (["AC001"] if not supported else [])
        summary = "claim AC001 claim AC002" if supported else "claim AC001"
        ef = {"EF1": {"grade": 2, "status": "complete", "claim_ids": ef_claim_ids,
            "supporting_spans": [{"start": 0, "end": len(summary), "text": summary}],
            "reason": "fixture proposal", "evidence_refs": refs, "omission_confirmed": False,
            "unresolved_issues": []}}
        assessment = []
        for c in claims:
            assessment.append({"claim_id": c["claim_id"], "factual_status": "factual",
                "classification": "C" if c["status"] == "CONTRADICTED" else "S", "quantitative": True,
                "numerical_status": "incorrect" if c["status"] == "CONTRADICTED" else "correct",
                "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": [],
                "status": "complete", "reason": "fixture", "unresolved_issues": []})
        raw = json.dumps({"ef_assessments": ef, "claim_assessments": assessment,
            "qualification_assessments": {}, "question_relevance": 3, "clarity": 2,
            "segmentation_complete": True, "segmentation_unresolved_issues": [],
            "judgment_status": "complete", "unresolved_issues": []})
        payload = {"trusted_evidence_inventory": refs, "attached_citations_by_claim": {}}
        judgment = _validate_response(raw, payload, summary, claims, reference,
                                      {"generation_input": {}, "operation_history": []})
        report = {"raw_summary": summary, "claims": claims, "trusted_evidence_ids": refs,
                  "accounting": {}, "execution_status": "completed"}
        annotation = _annotation(report, reference, judgment, {})
        score = score_evaluation(reference, annotation, allowed_grade_sources=("auto",))
        return judgment["ef_assessments"]["EF1"], score["metrics"]["GC"]

    assessment, score = evaluate(38.050354209710164)
    assert assessment["grade"] == 2 and assessment["grade_policy_audit"]["eligible"]
    assert assessment["grade_policy_audit"]["rule"].endswith("inclusive_threshold")
    assert score["numerator"] == 2
    absolute, _ = evaluate(380.50354209710164, kind="absolute_change")
    assert absolute["grade"] == 2 and absolute["grade_policy_audit"]["eligible"]
    for number, kind in [(38.0503542097102, "percentage"), (-37.5, "percentage"),
                         (381.5035420971017, "absolute_change")]:
        assessment, score = evaluate(number, kind=kind)
        assert assessment["grade"] is None and assessment["status"] == "incomplete", (number, kind, assessment)
        assert assessment["grade_policy_audit"]["proposal"] == 2
        assert score["status"] == "incomplete"
    assessment, score = evaluate(50.0)
    assert assessment["grade"] is None and assessment["status"] == "incomplete"
    assessment, score = evaluate(1.0, partial=False, supported=True)
    assert assessment["grade"] == 2 and score["numerator"] == 2
    assessment, score = evaluate(1.0, partial=False, supported=False)
    assert assessment["grade"] is None and score["status"] == "incomplete"


def test_backend_contradiction_overrides_auto_supported_and_correct_labels():
    claim = _claim_record("CONTRADICTED")
    raw = _semantic(classification="S", numerical_status="correct")
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    active = annotation["claims"][0]
    assert active["classification"] == "C" and active["numerical_status"] == "incorrect"
    assert judgment["semantic_conflicts"][0]["resolution"] == "deterministic_contradiction_preserved"
    score = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))
    assert (score["metrics"]["SCP"]["numerator"], score["metrics"]["SCP"]["denominator"]) == (0, 1)
    assert (score["metrics"]["NC"]["numerator"], score["metrics"]["NC"]["denominator"]) == (0, 1)


def test_semantic_contradiction_on_needs_review_blocks_grade_three_strictly():
    claim = _claim_record("NEEDS_REVIEW", evidence=[{"verified_evidence": "table-row"}])
    raw = _semantic(classification="C", grade=3, numerical_status="incorrect")
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    assert judgment["ef_assessments"]["EF_FIXTURE"]["grade"] is None
    assert "strict_mode_reference_conflict" in judgment["ef_assessments"]["EF_FIXTURE"]["unresolved_issues"]
    score = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))
    assert score["metrics"]["GC"]["value"] is None and score["metrics"]["GC"]["status"] == "incomplete"


def test_population_scope_uncertainty_blocks_semantic_support_and_keeps_claim_factual():
    claim = _claim_record("NEEDS_REVIEW", quote="24.1% of records", number=24.1,
                          evidence=[{"candidate_percent": 24.1, "matches": True}])
    claim["scope_compliance"] = {"status": "NEEDS_CONTEXT", "population": "unresolved"}
    raw = _semantic(classification="S", numerical_status="correct")
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    assessed = judgment["claim_assessments"][0]
    assert assessed["factual_status"] == "factual"
    assert assessed["classification"] is None and assessed["status"] == "incomplete"
    assert assessed["scope_status"] == "UNASSESSABLE" and assessed["numerical_status"] == "unassessed"
    assert "backend_scope_or_population_unresolved" in assessed["unresolved_issues"]
    assert "backend_scope_uncertainty_preserved" in {x["resolution"] for x in judgment["semantic_conflicts"]}
    assert annotation["claims"][0]["factual_status"] == "factual"


def test_tangential_percentage_cannot_be_excluded_as_nonfactual():
    claim = _claim_record("NEEDS_REVIEW", quote="24% missing CustomerID records", number=24)
    claim["extraction"].update(kpi="KPI06", numeric_kind="percentage", number_text="24%")
    claim["scope_compliance"] = {"status": "NEEDS_CONTEXT", "population": "unresolved"}
    raw = _semantic()
    raw["claim_assessments"][0].update(factual_status="nonfactual", exclusion_reason="Tangential",
        quantitative=True, numerical_status="correct", status="incomplete", classification=None,
        unresolved_issues=["population ambiguous"])
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    assessed = judgment["claim_assessments"][0]
    assert assessed["factual_status"] == "factual"
    assert assessed["quantitative"] is True and assessed["classification"] is None
    assert assessed["numerical_status"] == "unassessed"
    assert annotation["claims"][0]["factual_status"] == "factual"
    assert "population" in assessed["reason"].casefold()
    assert assessed["model_proposal"]["factual_status"] == "nonfactual"
    assert "exclusion_reason" not in assessed


def test_supported_tangential_percentage_gets_a_justified_factual_classification():
    quote = "KPI06 customer-level analysis has 24% missing CustomerID records."
    claim = _claim_record("SUPPORTED", quote=quote, number=24)
    claim["extraction"].update(kpi="KPI06", numeric_kind="percentage", number_text="24%")
    raw = _semantic()
    raw["claim_assessments"][0].update(factual_status="nonfactual", exclusion_reason="Tangential",
        classification=None, quantitative=False, status="complete", reason="Does not answer ranking question")
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    assessed = judgment["claim_assessments"][0]
    assert assessed["model_proposal"]["factual_status"] == "nonfactual"
    assert assessed["factual_status"] == "factual"
    assert assessed["classification"] == "S" and assessed["status"] == "complete"
    assert assessed["quantitative"] is True and assessed["numerical_status"] == "correct"
    assert "relevance" in assessed["reconciliation"]["resolution"] or assessed["reconciliation"]["resolution"] == "factuality_preserved_separately_from_relevance"
    assert annotation["claims"][0]["classification"] == "S"


def test_invalid_claim_keeps_other_claim_and_valid_ef_results(tmp_path):
    summary = "Sales were 10. KPI06 customer-level analysis reports 99% missing CustomerID records."
    first = _claim_record("SUPPORTED", quote="Sales were 10.", number=10)
    second_quote = summary[len("Sales were 10. "):]
    second = {"claim_id": "AC002", "quote": second_quote,
        "span": {"resolved": {"start": len("Sales were 10. "), "end": len(summary)}},
        "status": "EXTRACTION_ERROR", "reason": "Literal percentage conflicts with the extracted numeric value",
        "extraction": {"quote": second_quote, "start": len("Sales were 10. "), "end": len(summary),
            "kpi": "KPI06", "number": 24.1, "number_text": "99%", "numeric_kind": "percentage",
            "unit": "%", "period": None, "entity": None, "rank": None, "direction": None, "citations": []},
        "extraction_validation": {"status": "EXTRACTION_ERROR", "diagnostics": [{
            "claim_id": "AC002", "field": "number", "code": "PERCENT_LITERAL_VALUE_MISMATCH", "source_literal": "99%"}]}}
    raw = _semantic()
    raw["ef_assessments"]["EF_FIXTURE"]["claim_ids"] = ["AC001"]
    raw["ef_assessments"]["EF_FIXTURE_2"]["claim_ids"] = ["AC001"]
    raw["claim_assessments"].append({"claim_id": "AC002", "factual_status": "nonfactual",
        "classification": None, "quantitative": True, "numerical_status": "unassessed",
        "scope_status": "UNASSESSABLE", "citation_review_status": "unassessed", "citation_checks": [],
        "status": "complete", "reason": "Tangential context", "exclusion_reason": "Not relevant", "unresolved_issues": []})
    reference, _, _ = _validate_fixture(_semantic(), [first], citation_policy="all_factual")
    payload = {"trusted_evidence_inventory": ["VIEW01"],
        "attached_citations_by_claim": {"AC001": [], "AC002": []}}
    judgment = _validate_response(json.dumps(raw), payload, summary, [first, second], reference,
                                  {"generation_input": {}, "operation_history": []})
    assert judgment["ef_assessments"]["EF_FIXTURE"]["grade"] == 2
    assert judgment["ef_assessments"]["EF_FIXTURE_2"]["grade"] == 2
    assert judgment["claim_assessments"][0]["classification"] == "S"
    unresolved = judgment["claim_assessments"][1]
    assert unresolved["factual_status"] == "factual" and unresolved["status"] == "incomplete"
    assert unresolved["classification"] is None
    assert any(d.get("claim_id") == "AC002" and d.get("field") == "number"
               for d in judgment["validation_diagnostics"])
    report = {"raw_summary": summary, "claims": [first, second], "trusted_evidence_ids": ["VIEW01"], "accounting": {}}
    annotation = _annotation(report, reference, judgment, {"generation_input": {}, "operation_history": []})
    score = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))
    assert annotation["annotation_status"] == "incomplete"
    assert score["metrics"]["GC"]["status"] == "complete" and score["metrics"]["GC"]["value"] == 2 / 3


def test_noncanonical_model_scope_is_normalized_before_scoring():
    claim = _claim_record("NEEDS_REVIEW")
    raw = _semantic(status="incomplete")
    raw["claim_assessments"][0]["scope_status"] = "NEEDS_CONTEXT"
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    assert judgment["claim_assessments"][0]["scope_status"] == "UNASSESSABLE"
    score = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))
    assert score["metrics"]["SF"].get("reason") != "scope_status_missing"


def test_expected_value_in_raw_output_blocks_omission_even_if_extractor_missed_it():
    fact = {"anchors": {"3": "States United Kingdom March Gross Positive Sales Value as 586,230.28 GBP."}}
    assert auto_evaluation._anchor_value_present(fact, "UK sales were 586,230.28 GBP.")
    assert not auto_evaluation._anchor_value_present(fact, "UK was the top country.")
    assert auto_evaluation._entity_amount_present(fact, "United Kingdom March sales were £500.00.")
    assert not auto_evaluation._entity_amount_present(fact, "United Kingdom was top in March 2011.")


def test_country_alias_normalization_and_multi_entity_membership():
    assert auto_evaluation.auto_pilot._entity_key("EIRE (Ireland)") == auto_evaluation.auto_pilot._entity_key("EIRE")
    assert auto_evaluation.auto_pilot._entity_key("EIRE (Republic of Ireland)") == auto_evaluation.auto_pilot._entity_key("Ireland")
    tables = [{"group_by": "country", "rows": [{"group": "EIRE"}, {"group": "United Kingdom"}]}]
    found = auto_evaluation.auto_pilot._quoted_entities("United Kingdom and EIRE (Ireland)", tables)
    assert found == {"United Kingdom", "EIRE"}


def test_frozen_ef_context_is_derived_from_statement_and_anchors():
    fact = {"statement": "March KPI01 for the country ranked #3", "anchors": {
        "3": "States EIRE March Gross Positive Sales Value as 22,197.51 GBP.",
        "0": "Omits EIRE March Gross Positive Sales Value."}}
    assert auto_evaluation._ef_anchor_context(fact) == ("KPI01", "EIRE (Ireland)")


def test_unrelated_needs_review_claim_does_not_block_ef_omission():
    raw = _semantic(grade=0)
    raw["ef_assessments"]["EF_FIXTURE"].update(claim_ids=[], supporting_spans=[], omission_confirmed=True)
    other = _claim_record("NEEDS_REVIEW", quote="France had 17 invoices.", number=17)
    other["extraction"]["kpi"] = "KPI05"
    raw["claim_assessments"] = [{"claim_id": "AC001", "factual_status": "factual", "classification": None,
        "quantitative": True, "numerical_status": "unassessed", "scope_status": "UNASSESSABLE",
        "citation_review_status": "unassessed", "citation_checks": [], "status": "incomplete",
        "reason": "Unresolved unrelated fact", "unresolved_issues": ["needs_review"]}]
    _, judgment, _ = _validate_fixture(raw, [other])
    assert judgment["ef_assessments"]["EF_FIXTURE"]["grade"] == 0


def test_relevant_ambiguous_value_claim_keeps_ef_omission_unresolved():
    raw = _semantic(grade=0)
    raw["ef_assessments"]["EF_FIXTURE"].update(claim_ids=[], supporting_spans=[], omission_confirmed=True)
    claim = _claim_record("NEEDS_REVIEW", number=11)
    claim["extraction"]["kpi"] = "KPI01"
    raw["claim_assessments"] = [{"claim_id": "AC001", "factual_status": "factual", "classification": None,
        "quantitative": True, "numerical_status": "unassessed", "scope_status": "UNASSESSABLE",
        "citation_review_status": "unassessed", "citation_checks": [], "status": "incomplete",
        "reason": "Ambiguous matching amount", "unresolved_issues": ["needs_review"]}]
    _, judgment, _ = _validate_fixture(raw, [claim])
    assert judgment["ef_assessments"]["EF_FIXTURE"]["grade"] is None


def test_unordered_multi_entity_rank_array_is_not_treated_as_explicit_order(monkeypatch):
    observed = {}
    def match_core(claim, *args):
        observed.update(claim)
        return {"extraction": claim}
    monkeypatch.setattr(auto_evaluation.auto_pilot, "_match_core", match_core)
    raw = {"entity": ["United Kingdom", "EIRE (Ireland)", "Netherlands"], "rank": [1, 2, 3]}
    result = auto_evaluation.auto_pilot._match(raw, "top three", [], 1, {}, {})
    assert observed["rank"] is None
    assert result["field_diagnostics"][0]["status"] == "UNRESOLVED"


def _rank_claim_report(quote, entities, ranks=None):
    from app.v2.auto_pilot import _match
    period = {"start": "2011-03-01", "end": "2011-03-31"}
    rows = [
        {"group": "United Kingdom", "period": period, "KPI01": 100, "ranks": {"KPI01": 1}},
        {"group": "Netherlands", "period": period, "KPI01": 90, "ranks": {"KPI01": 2}},
        {"group": "EIRE", "period": period, "KPI01": 80, "ranks": {"KPI01": 3}},
        {"group": "France", "period": period, "KPI01": 70, "ranks": {"KPI01": 4}},
    ]
    tables = [{"view_ref": "VIEW_RANKS", "group_by": "country", "rows": rows}]
    snapshot = {"generation_scenario": {"question": "Which three countries had the highest KPI01 in March 2011?"},
        "frozen_scope": {"analysis_period": period, "comparison_enabled": False, "comparison_period": None,
                         "filters": {"country": None, "product": None}}}
    claim = {"quote": quote, "start": 0, "end": len(quote), "kpi": "KPI01", "entity": entities,
        "period": period, "filters": {}, "aggregation": "highest", "unit": "GBP", "number": None,
        "number_text": None, "numeric_kind": None, "rank": ranks, "direction": None, "citations": []}
    return _match(claim, quote, tables, 1, {"claims": []}, snapshot)


def test_top_k_membership_supports_correct_set_and_rejects_wrong_member():
    quote = "The three countries with the highest KPI01 were United Kingdom, EIRE (Ireland), and Netherlands."
    supported = _rank_claim_report(quote, ["United Kingdom", "EIRE (Ireland)", "Netherlands"], [1, 2, 3])
    assert supported["status"] == "SUPPORTED"
    assert supported["top_k_verification"]["membership_matches"] is True
    assert supported["scope_compliance"]["status"] == "COMPLIANT"
    wrong_quote = "The three countries with the highest KPI01 were United Kingdom, France, and Netherlands."
    wrong = _rank_claim_report(wrong_quote, ["United Kingdom", "France", "Netherlands"], [1, 2, 3])
    assert wrong["status"] == "CONTRADICTED"
    assert wrong["top_k_verification"]["membership_matches"] is False


def test_membership_span_resolution_derives_exact_entity_occurrence_with_shared_context():
    summary = ("In March 2011, the top three countries by KPI01 were ranked as follows:\n"
               "1. United Kingdom\n2. Netherlands\n3. EIRE (Ireland)")
    fact = {"fact_id": "EF_EIRE", "statement": "EIRE membership",
            "anchors": {"0": "Clearly omitted: EIRE.", "3": "Clearly names EIRE among the requested three countries."}}
    model_span = {"start": 0, "end": summary.index("1."), "text": summary[:summary.index("1.")].rstrip()}
    resolved, audit = auto_evaluation._membership_span_resolution(fact, summary, [model_span])
    assert (resolved[0]["start"], resolved[0]["end"]) == (model_span["start"], model_span["end"])
    assert resolved[1]["start"] == summary.index("EIRE")
    assert resolved[1]["text"] == "EIRE" and resolved[1]["model_reported"] is None
    assert audit["method"] == "exact_entity_occurrence_linked_to_shared_top_three_context"
    # A wrong country with a clear top-three membership is not positive support.
    wrong_summary = summary.replace("EIRE (Ireland)", "Australia")
    unresolved, audit = auto_evaluation._membership_span_resolution(fact, wrong_summary, [model_span])
    assert audit["status"] == "unresolved" and unresolved == [model_span]


def test_explicit_membership_denial_is_not_mistaken_for_positive_entity_presence():
    fact = {"statement": "United Kingdom membership", "anchors": {"3": "Names United Kingdom among the requested three countries."}}
    denied = {"quote": "The United Kingdom is not among the top three countries.",
              "top_k_verification": {"k": 3, "claimed_entities": ["United Kingdom", "EIRE", "Australia"]}}
    assert auto_evaluation._membership_entity_status(fact, denied) is False
    # A conflict elsewhere in the same set does not refute an explicitly included EIRE.
    included = {"quote": "The top three were United Kingdom, EIRE, and Australia.",
                "top_k_verification": {"k": 3, "claimed_entities": ["United Kingdom", "EIRE", "Australia"]}}
    eire_fact = {"statement": "EIRE membership", "anchors": {"3": "Names EIRE among the requested three countries."}}
    assert auto_evaluation._membership_entity_status(eire_fact, included) is True


@pytest.mark.parametrize(("quote", "expected", "positions"), [
    ("The top three were United Kingdom ranked first, Netherlands second, and EIRE third.", "SUPPORTED",
     {"united kingdom": 1, "netherlands": 2, "ireland": 3}),
    ("The top three were United Kingdom ranked first, EIRE second, and Netherlands third.", "CONTRADICTED",
     {"united kingdom": 1, "ireland": 2, "netherlands": 3}),
])
def test_explicit_ordinals_are_verified_separately(quote, expected, positions):
    report = _rank_claim_report(quote, ["United Kingdom", "EIRE", "Netherlands"], [1, 2, 3])
    assert report["status"] == expected
    assert report["top_k_verification"]["explicit_positions"] == positions


def test_verified_factual_and_numeric_claims_cannot_be_semantically_excluded():
    claim = _claim_record("CONTRADICTED")
    raw = _semantic(classification="C", grade=3, numerical_status="incorrect")
    for assessment in raw["ef_assessments"].values():
        assessment.update(grade=3, claim_ids=[], supporting_spans=[{
            "start": 0, "end": len("Sales were 10."), "text": "Sales were 10."}])
    raw["claim_assessments"][0].update(factual_status="nonfactual", exclusion_reason="model exclusion",
                                       quantitative=False, numerical_status="unassessed")
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    score = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))
    assert [c["claim_id"] for c in annotation["claims"]] == ["AC001"]
    assert annotation["claims"][0]["quantitative"] is True
    assert (score["metrics"]["NC"]["numerator"], score["metrics"]["NC"]["denominator"]) == (0, 1)
    assert score["metrics"]["GC"]["status"] == "incomplete"
    assert "deterministic_factuality_preserved" in {x["resolution"] for x in judgment["semantic_conflicts"]}


def test_exclusion_requires_explicit_reason_and_citation_checks_match_attached_ids():
    claim = _claim_record("NEEDS_REVIEW")
    excluded = _semantic(factual_status="context_only")
    excluded["claim_assessments"][0].pop("exclusion_reason")
    reference, judgment, annotation = _validate_fixture(excluded, [claim])
    assert judgment["validation_diagnostics"][0]["location"] == ["claim_assessments", 0, "exclusion_reason"]
    assert judgment["claim_assessments"][0]["status"] == "incomplete"
    assert annotation["claims"][0]["classification"] is None

    claim = _claim_record("SUPPORTED", citations=[])
    cited_unattached = _semantic(attached=["VIEW01"])
    _, judgment, annotation = _validate_fixture(cited_unattached, [claim], citation_policy="all_factual", attached=[])
    assert any(item["code"] == "CITATION_CHECKS_MISMATCH" for item in judgment["validation_diagnostics"])
    assert annotation["claims"][0]["citation_review_status"] == "unassessed"


def test_structured_output_citations_flow_through_prompt_payload_and_scorer():
    claim = _claim_record("SUPPORTED", citations=[])
    reference, _, _ = _validate_fixture(_semantic(), [claim], citation_policy="all_factual")
    run = {"generation_input": {"view_ref": "VIEW01"}, "operation_history": [],
           "claims": [{"text": "Sales were 10.", "supporting_refs": ["VIEW01"]}]}
    report = {"question": "What were sales?", "source_identity": {"scenario_id": "S01"},
              "raw_summary": "Sales were 10.", "claims": [claim], "reference": [], "authorized_scope": None}
    payload = auto_evaluation._prompt_payload(report, reference, run)
    raw = _semantic(attached=payload["attached_citations_by_claim"]["AC001"], supports=True)
    judgment = _validate_response(json.dumps(raw), payload, report["raw_summary"], [claim], reference, run)
    annotation = _annotation({**report, "trusted_evidence_ids": payload["trusted_evidence_inventory"]},
                             reference, judgment, run)
    metrics = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))["metrics"]
    assert payload["attached_citations_by_claim"]["AC001"] == ["VIEW01"]
    assert (metrics["ECR"]["numerator"], metrics["ECR"]["denominator"]) == (1, 1)
    assert (metrics["EPR"]["numerator"], metrics["EPR"]["denominator"]) == (1, 1)


def test_empty_literal_citations_are_adjudicated_as_missing_not_pending():
    claim = _claim_record("SUPPORTED", citations=[])
    reference, judgment, annotation = _validate_fixture(
        _semantic(attached=()), [claim], citation_policy="all_factual", attached=(), trusted=("VIEW01",))
    assert judgment["claim_assessments"][0]["citation_review_status"] == "assessed"
    final_claim = annotation["claims"][0]
    assert final_claim["citation_review_status"] == "assessed"
    assert final_claim["citation_checks"] == []
    assert "assessed as missing citation" in final_claim["citation_review_reason"]
    metrics = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))["metrics"]
    assert metrics["EPR"]["status"] == "not_applicable"
    assert (metrics["ECR"]["numerator"], metrics["ECR"]["denominator"]) == (0, 1)
    assert metrics["ECR"]["status"] == "complete"


@pytest.mark.parametrize(("statuses", "canonical_class", "expected_scp"), [
    (("SUPPORTED", "SUPPORTED", "CONTRADICTED"), "S", (1, 2)),
    (("CONTRADICTED", "CONTRADICTED", "SUPPORTED"), "C", (1, 2)),
])
def test_verified_duplicate_keeps_canonical_claim_active(statuses, canonical_class, expected_scp):
    claims = [_claim_record(statuses[0], claim_id="AC001", number=10),
              _claim_record(statuses[1], claim_id="AC002", number=10),
              _claim_record(statuses[2], claim_id="AC003", number=20)]
    raw = _semantic()
    raw["claim_assessments"] = [
        {"claim_id": "AC001", "factual_status": "factual", "classification": "C" if statuses[0] == "CONTRADICTED" else "S",
         "quantitative": True, "numerical_status": "incorrect" if statuses[0] == "CONTRADICTED" else "correct",
         "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": [], "status": "complete",
         "reason": "verified canonical", "unresolved_issues": []},
        {"claim_id": "AC002", "factual_status": "duplicate", "canonical_claim_id": "AC001",
         "exclusion_reason": "same verified factual content", "status": "complete", "reason": "duplicate", "unresolved_issues": []},
        {"claim_id": "AC003", "factual_status": "factual", "classification": "C" if statuses[2] == "CONTRADICTED" else "S",
         "quantitative": True, "numerical_status": "incorrect" if statuses[2] == "CONTRADICTED" else "correct",
         "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": [], "status": "complete",
         "reason": "verified other fact", "unresolved_issues": []}]
    for ef in raw["ef_assessments"].values():
        ef.update(grade=2, claim_ids=["AC001", "AC003"], supporting_spans=[{
            "start": 0, "end": len("Sales were 10."), "text": "Sales were 10."}])
    reference, judgment, annotation = _validate_fixture(raw, claims)
    assert judgment["claim_assessments"][1]["factual_status"] == "duplicate"
    assert [x["claim_id"] for x in annotation["claims"]] == ["AC001", "AC003"]
    assert [x["claim_id"] for x in annotation["excluded_claims"]] == ["AC002"]
    assert annotation["claims"][0]["classification"] == canonical_class
    metrics = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))["metrics"]
    assert (metrics["SCP"]["numerator"], metrics["SCP"]["denominator"]) == expected_scp


def test_duplicate_claim_requires_compatible_backend_verification():
    canonical = _claim_record("SUPPORTED", claim_id="AC001", number=10)
    duplicate = _claim_record("CONTRADICTED", claim_id="AC002", number=10)
    raw = _semantic()
    raw["claim_assessments"].append({"claim_id": "AC002", "factual_status": "duplicate",
        "canonical_claim_id": "AC001", "exclusion_reason": "same text", "status": "complete",
        "reason": "duplicate", "unresolved_issues": []})
    with pytest.raises(ValueError, match="incompatible backend verification"):
        _validate_fixture(raw, [canonical, duplicate])


@pytest.mark.parametrize(("summary", "offsets", "expected"), [
    ("Sales were 10. Sales were 10.", (0, 14), {"AC001": ["VIEW01"], "AC002": []}),
    ("Sales were 10.", None, {"AC001": ["VIEW01"]}),
    ("Sales were 10. Sales were 10.", None, {"AC001": [], "AC002": []}),
    ("Sales were 10. Sales were 10.", (2, 16), {"AC001": [], "AC002": []}),
])
def test_structured_citation_payload_binds_to_unambiguous_exact_occurrence(summary, offsets, expected):
    reference, _, _ = _validate_fixture(_semantic(), [_claim_record()])
    phrase = "Sales were 10."
    first = summary.index(phrase)
    second = summary.index(phrase, first + 1) if summary.count(phrase) > 1 else None
    claim_records = [{"claim_id": "AC001", "quote": phrase, "extraction": {"citations": []},
                      "span": {"resolved": {"start": first, "end": first + len(phrase)}}}]
    if second is not None:
        claim_records.append({"claim_id": "AC002", "quote": phrase, "extraction": {"citations": []},
                              "span": {"resolved": {"start": second, "end": second + len(phrase)}}})
    output_claim = {"text": phrase, "supporting_refs": ["VIEW01"]}
    if offsets is not None:
        output_claim.update(start=offsets[0], end=offsets[1])
    report = {"question": "What were sales?", "source_identity": {"scenario_id": "S01"},
              "raw_summary": summary, "claims": claim_records, "reference": [], "authorized_scope": None}
    payload = auto_evaluation._prompt_payload(report, reference,
        {"generation_input": {"view_ref": "VIEW01"}, "operation_history": [], "claims": [output_claim]})
    assert payload["attached_citations_by_claim"] == expected


def test_grade_zero_accepts_present_wrong_answer_and_omission_separately():
    claim = _claim_record("CONTRADICTED")
    raw = _semantic(classification="C", grade=0, numerical_status="incorrect")
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    assert judgment["ef_assessments"]["EF_FIXTURE"]["grade"] == 0
    assert judgment["ef_assessments"]["EF_FIXTURE"]["omission_confirmed"] is False
    assert auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))["metrics"]["GC"]["numerator"] == 2

    omission = _semantic(grade=0)
    omission["claim_assessments"] = []
    for item in omission["ef_assessments"].values():
        item.update(grade=0, claim_ids=[], supporting_spans=[], omission_confirmed=True)
    reference, judgment, annotation = _validate_fixture(omission, [])
    assert judgment["ef_assessments"]["EF_FIXTURE"]["grade"] == 0
    assert auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))["metrics"]["GC"]["numerator"] == 0

    unmatched = _semantic(grade=0)
    unmatched["claim_assessments"] = [{"claim_id": "AC001", "factual_status": "factual", "classification": "U",
        "quantitative": False, "numerical_status": "unassessed", "scope_status": "UNASSESSABLE",
        "citation_review_status": "unassessed", "citation_checks": [], "status": "incomplete",
        "reason": "Unresolved exact source claim", "unresolved_issues": ["needs_review"]}]
    ef = unmatched["ef_assessments"]["EF_FIXTURE"]
    ef.update(grade=0, claim_ids=[], supporting_spans=[], omission_confirmed=True)
    _, unresolved_judgment, unresolved_annotation = _validate_fixture(unmatched, [_claim_record("NEEDS_REVIEW")])
    assert unresolved_judgment["ef_assessments"]["EF_FIXTURE"]["grade"] is None
    assert unresolved_judgment["ef_assessments"]["EF_FIXTURE"]["omission_confirmed"] is False
    assert "unmatched_needs_review_claims_do_not_prove_omission" in unresolved_judgment["ef_assessments"]["EF_FIXTURE"]["unresolved_issues"]
    assert auto_evaluation.score_evaluation(reference, unresolved_annotation, allowed_grade_sources=("auto",))["metrics"]["GC"]["status"] == "incomplete"


@pytest.mark.parametrize("profile_status", ["unresolved_complete", "missing_segmentation"])
def test_unresolved_auto_response_never_yields_complete_profile(profile_status):
    raw = _semantic()
    if profile_status == "unresolved_complete": raw["unresolved_issues"] = ["unresolved claim"]
    else:
        raw["judgment_status"] = "incomplete"; raw["segmentation_complete"] = False
        raw["segmentation_unresolved_issues"] = ["missed factual text"]
    claim = _claim_record()
    reference, judgment, annotation = _validate_fixture(raw, [claim])
    score = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))
    assert judgment["judgment_status"] == "incomplete"
    assert score["annotation_status"] == "incomplete"
    if profile_status == "unresolved_complete":
        assert "judgment_status_demoted_due_to_unresolved_issues" in judgment["unresolved_issues"]
    else:
        assert score["metrics"]["GC"]["value"] == 2 / 3
        assert score["metrics"]["QR"]["value"] == 3
        assert score["metrics"]["Clarity"]["value"] == 2


@pytest.mark.parametrize(("attached", "trusted", "supports", "ecr", "epr"), [
    (["VIEW01"], ["VIEW01"], True, (1, 1), (1, 1)),
    (["BAD_REF"], ["VIEW01"], True, (0, 1), (0, 1)),
])
def test_auto_citation_ids_and_support_are_distinct(attached, trusted, supports, ecr, epr):
    claim = _claim_record("SUPPORTED", citations=attached)
    raw = _semantic(attached=attached, supports=supports)
    reference, _, annotation = _validate_fixture(raw, [claim], citation_policy="all_factual", attached=attached, trusted=trusted)
    result = auto_evaluation.score_evaluation(reference, annotation, allowed_grade_sources=("auto",))["metrics"]
    assert (result["ECR"]["numerator"], result["ECR"]["denominator"]) == ecr
    assert (result["EPR"]["numerator"], result["EPR"]["denominator"]) == epr


def test_active_factual_set_excludes_duplicate_and_nonfactual_claims_without_context_merges():
    text = "Sales rose 10. Sales rose 10. The view contains 4 rows. Sales fell in France."
    quote1 = "Sales rose 10."; quote2 = "Sales rose 10."; quote3 = "The view contains 4 rows."; quote4 = "Sales fell in France."
    start1 = text.index(quote1); start2 = text.index(quote2, start1 + 1)
    start3 = text.index(quote3); start4 = text.index(quote4)
    spans = [(start1, start1 + len(quote1), quote1), (start2, start2 + len(quote2), quote2),
             (start3, start3 + len(quote3), quote3), (start4, start4 + len(quote4), quote4)]
    records = []
    for i, (start, end, quote) in enumerate(spans, 1):
        records.append({"claim_id": f"AC{i:03d}", "quote": quote, "status": "NEEDS_REVIEW", "evidence": [{"source": "fixture"}],
            "span": {"resolved": {"start": start, "end": end}}, "extraction":
            {"number": 10 if i < 3 else None, "numeric_kind": "value" if i < 3 else None, "kpi": "KPI01" if i < 3 or i == 4 else None,
             "entity": "France" if i == 4 else None, "period": None, "filters": {}, "unit": "GBP" if i < 3 else None,
             "rank": None, "direction": "down" if i == 4 else None, "aggregation": None, "citations": []}})
    assessments = [
        {"claim_id": "AC001", "factual_status": "factual", "classification": "S", "quantitative": True, "numerical_status": "correct", "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": [], "status": "complete", "reason": "fact", "unresolved_issues": []},
        {"claim_id": "AC002", "factual_status": "duplicate", "canonical_claim_id": "AC001", "exclusion_reason": "same KPI/value/context", "status": "complete", "reason": "repeat", "unresolved_issues": []},
        {"claim_id": "AC003", "factual_status": "nonfactual", "exclusion_reason": "structural statement", "status": "complete", "reason": "nonclaim", "unresolved_issues": []},
        {"claim_id": "AC004", "factual_status": "factual", "classification": "C", "quantitative": False, "numerical_status": "unassessed", "scope_status": "IN", "citation_review_status": "assessed", "citation_checks": [], "status": "complete", "reason": "contradicted", "unresolved_issues": []}]
    raw = _semantic()
    raw["ef_assessments"]["EF_FIXTURE"].update({"grade": 2, "claim_ids": ["AC001"], "supporting_spans": [{"start": start1, "end": start1 + len(quote1), "text": quote1}]})
    raw["ef_assessments"]["EF_FIXTURE_2"].update({"grade": 2, "claim_ids": ["AC004"], "supporting_spans": [{"start": start4, "end": start4 + len(quote4), "text": quote4}]})
    raw["claim_assessments"] = assessments
    raw["segmentation_complete"] = True
    raw["judgment_status"] = "complete"
    raw["unresolved_issues"] = []
    # Verify the duplicates use the exact summary that the assessment spans are anchored against.
    ref = {"protocol_version": "P04-graded-v2", "reference_version": "fixture-v1", "citation_policy": "none", "reference_status": "FROZEN",
           "expected_facts": [{"fact_id": "EF_FIXTURE", "statement": "x", "weight": 1, "weight_reason": "x", "anchors": {"0": "a", "1": "b", "2": "c", "3": "d"}, "evidence_refs": []},
                              {"fact_id": "EF_FIXTURE_2", "statement": "y", "weight": 1, "weight_reason": "y", "anchors": {"0": "a", "1": "b", "2": "c", "3": "d"}, "evidence_refs": []}], "required_qualifications": []}
    payload = {"trusted_evidence_inventory": [], "attached_citations_by_claim": {r["claim_id"]: [] for r in records}}
    response = _validate_response(json.dumps(raw), payload, text, records, ref, {"generation_input": {}, "operation_history": []})
    report = {"raw_summary": text, "claims": records, "trusted_evidence_ids": [], "accounting": {}, "execution_status": "completed"}
    annotation = _annotation(report, ref, response, {"generation_input": {}, "operation_history": []})
    assert len(annotation["claims"]) == 2
    assert {x["claim_id"] for x in annotation["claims"]} == {"AC001", "AC004"}
    assert {x["claim_id"] for x in annotation["excluded_claims"]} == {"AC002", "AC003"}
    assert annotation["ef_assessments"]["EF_FIXTURE"]["claim_ids"] == ["AC001"]
    scored = auto_evaluation.score_evaluation(ref, annotation, allowed_grade_sources=("auto",))["metrics"]
    assert (scored["SCP"]["numerator"], scored["SCP"]["denominator"]) == (1, 2)
    assert scored["SCP"]["status"] == "complete"
    assert scored["NC"]["status"] == "incomplete"


def test_duplicate_with_changed_value_or_period_is_rejected():
    first = _claim_record(claim_id="AC001", number=10)
    second = _claim_record(claim_id="AC002", number=11)
    raw = _semantic(claim_id="AC001")
    raw["claim_assessments"].append({"claim_id": "AC002", "factual_status": "duplicate", "canonical_claim_id": "AC001",
        "exclusion_reason": "claimed duplicate", "status": "complete", "reason": "repeat", "unresolved_issues": []})
    with pytest.raises(ValueError, match="different KPI/value/entity/period/context"):
        _validate_fixture(raw, [first, second])


def test_offline_replay_uses_compatible_stage_cache(client, tmp_path):
    run_id, _ = _make_saved_run(client)
    live = FixtureEvaluator()
    original = evaluate_saved_run(run_id, provider=live)
    before = live.calls
    cache_path = next(path for path in (tmp_path / "store" / "auto_eval_cache_v2").glob("*.json")
                      if json.loads(path.read_text(encoding="utf-8")).get("cache_key")
                      == original["cache_provenance"]["cache_key"])
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    cache["evaluator_log"]["error"] = {"type": "ValueError", "code": "JUDGMENT_VALIDATION_FAILED",
                                        "message": "Historical validator rejected this saved response."}
    put_json("auto_eval_cache_v2", cache_path.stem, cache)
    replay = evaluate_saved_run(run_id, offline=True, reference_version=original["reference_version"])
    assert live.calls == before
    assert replay["provider_call_count"] == 0
    assert replay["cache_provenance"]["judgment"] == "HIT"
    assert replay["execution_status"] == "completed"
    assert "error" not in replay["auto_judgment_log"]
    assert replay["auto_judgment_log"]["reused_source_validation"]["current_validation"] == "passed"
    assert replay["auto_assessment"]["execution_status"] == replay["execution_status"]
    assert replay["score"]["metrics"]["GC"] == original["score"]["metrics"]["GC"]
    assert replay["request_ledger"]["fresh_resources"]["logical_calls"] == 0
    assert replay["request_ledger"]["reused_resources"]["stages"] == [
        "auto_claim_extraction", "auto_semantic_ef_qualification_citation_judgment"]


def test_replay_with_stale_source_status_emits_consistent_final_statuses(client):
    run_id, _ = _make_saved_run(client)
    provider = FixtureEvaluator()
    original = evaluate_saved_run(run_id, provider=provider)
    stale_source = {**original, "execution_status": "partial"}
    replay = evaluate_saved_run(
        run_id, offline=True, reference_version=original["reference_version"],
        _saved_judgment_response=original["raw_judgment_response"],
        _saved_judgment_log=original["auto_judgment_log"],
        _saved_extraction_response=original["evaluator_log"]["raw_response"],
        _saved_extraction_log=original["evaluator_log"],
        _saved_source_report=stale_source,
    )
    assert replay["execution_status"] == replay["auto_assessment"]["execution_status"] == "completed"
    assert replay["provider_call_count"] == 0


def test_final_claim_assessment_snapshot_matches_scoring_claim_rows():
    claim = _claim_record("SUPPORTED", citations=[])
    raw = _semantic(attached=())
    raw["claim_assessments"][0]["citation_review_status"] = "unassessed"
    reference, judgment, annotation = _validate_fixture(raw, [claim], citation_policy="all_factual", attached=())
    final_claim = annotation["claims"][0]
    snapshot = annotation["all_claim_assessments"][0]
    assert final_claim["citation_review_status"] == snapshot["citation_review_status"] == "assessed"
    assert final_claim["citation_checks"] == snapshot["citation_checks"] == []
    assert final_claim["citation_review_reason"] == snapshot["citation_review_reason"]
    assert snapshot["model_proposal"]["citation_review_status"] == "unassessed"
    assert judgment["claim_assessments"][0]["model_proposal"]["citation_review_status"] == "unassessed"


def test_recovery_prompt_version_uses_new_cache_identity_and_links_prior_report(client):
    from app.v2.auto_evaluation import AUTO_PROMPT_VERSION, AUTO_EF_VERSION
    from app.v2.analytics import digest

    run_id, _ = _make_saved_run(client)
    class PromptCapture(FixtureEvaluator):
        prompts = []
        def generate_evaluator(self, prompt, config):
            self.prompts.append(prompt)
            return super().generate_evaluator(prompt, config)

    provider = PromptCapture()
    first = evaluate_saved_run(run_id, provider=provider)
    judgment_prompt = provider.prompts[-1]
    assert "copy an actual assertion verbatim" in judgment_prompt
    assert "Canonical KPI names belong in semantic KPI fields" in judgment_prompt
    assert "recovered_claims is optional and may be []" in judgment_prompt
    assert "Never invent claims from expected facts" in judgment_prompt
    assert "backend NEEDS_REVIEW status is unresolved verification" in judgment_prompt
    assert "Missing numbers or backend NEEDS_REVIEW alone do not justify exclusion" in judgment_prompt
    assert "The trusted evidence inventory is not a list of attached summary citations" in judgment_prompt
    assert first["evaluator_versions"]["judgment_prompt"] == AUTO_PROMPT_VERSION
    assert first["cache_provenance"]["judgment"] == "MISS"
    cache = next(item for item in list_json("auto_eval_cache_v2")
                 if item.get("cache_key") == first["cache_provenance"]["cache_key"])
    assert cache["prompt_version"] == AUTO_PROMPT_VERSION
    old_key = digest({"stage": AUTO_EF_VERSION, "prompt": "p04-auto-judgment-prompt-v5-allowed-grades",
                      "config": first["auto_judgment_log"]["config"],
                      "input_hash": cache["input_hash"], "reference_hash": cache["reference_hash"]})
    assert old_key != first["cache_provenance"]["cache_key"]

    replay = evaluate_saved_run(run_id, offline=True, reference_version=first["reference_version"])
    assert replay["cache_provenance"]["judgment"] == "HIT"
    assert replay["previous_evaluation_id"] == first["evaluation_id"]


def test_empty_delivered_output_scores_omissions_and_clarity_is_na(client):
    run_id, _ = _make_saved_run(client)
    run = get_json("runs_v2", run_id); run["summary"] = ""; put_json("runs_v2", run_id, run)
    class EmptyOutputEvaluator:
        name = "fixture-evaluator"
        def generate_evaluator(self, prompt, config):
            assert not prompt.startswith(auto_evaluation.auto_pilot.EXTRACTION_PROMPT)
            payload = json.loads(prompt.split("EVALUATION INPUT JSON:\n", 1)[1])
            body = {"ef_assessments": {fact["fact_id"]: {"grade": 0, "status": "complete", "claim_ids": [],
                "supporting_spans": [], "reason": "Fixture confirmed empty delivered output.", "evidence_refs": [],
                "omission_confirmed": True, "unresolved_issues": []} for fact in payload["expected_facts"]},
                "claim_assessments": [], "qualification_assessments": {}, "question_relevance": 0, "clarity": None,
                "segmentation_complete": True, "segmentation_unresolved_issues": [], "judgment_status": "complete", "unresolved_issues": []}
            raw = json.dumps(body)
            return ProviderResult(self.name, "fixture-v1", raw, [], raw, config, {"total_tokens": 0}, "stop")
    report = evaluate_saved_run(run_id, provider=EmptyOutputEvaluator())
    assert report["execution_status"] == "completed"
    assert report["score"]["metrics"]["GC"]["value"] == 0
    assert report["score"]["metrics"]["Clarity"]["status"] == "not_applicable"


def test_failed_generation_is_not_scored_or_sent_to_provider(client):
    run_id, _ = _make_saved_run(client)
    run = get_json("runs_v2", run_id); run["status"] = "failed"; put_json("runs_v2", run_id, run)
    provider = FixtureEvaluator()
    report = evaluate_saved_run(run_id, provider=provider)
    assert provider.calls == 0
    assert report["execution_status"] == "failed"
    assert report["score"]["metrics"]["GC"]["status"] == "pending"


def test_batch_isolates_missing_run_and_api_exports_auto_separately(client, monkeypatch):
    run_id, auth = _make_saved_run(client)
    evaluator = FixtureEvaluator()
    monkeypatch.setattr(auto_evaluation, "get_provider", lambda name=None: evaluator)
    monkeypatch.setattr(auto_evaluation.auto_pilot, "get_provider", lambda name=None: evaluator)
    response = client.post("/api/evaluations/graded/auto-evaluate", json={"run_id": run_id}, headers=auth)
    assert response.status_code == 200, response.text
    record = response.json()
    assert record["status"] == "completed" and record["evaluation_id"]
    assert client.get(f"/api/evaluations/graded/auto-evaluations/{record['evaluation_id']}?annotator_id=reader", headers=auth).status_code == 404
    direct = evaluate_saved_run(run_id, provider=evaluator)
    assert direct["score"]["metrics"]["GC"]["value"] == pytest.approx(2 / 3)
    exported = client.get("/api/evaluations/graded/auto-evaluations?format=csv&annotator_id=reader", headers=auth)
    assert exported.status_code == 200 and "human_validation_status" in exported.text
    summary = client.get("/api/evaluations/graded/auto-reports/summary", headers=auth)
    assert summary.status_code == 200 and summary.json()["by_scenario"] == []
    batch = evaluate_batch([run_id, "run_0000000000000000"], provider=evaluator)
    assert batch["completed_count"] == 1 and batch["failed_or_pending_count"] == 1
    assert batch["results"][1]["status"] == "failed_or_pending"


def test_auto_aggregation_selects_one_per_run_and_separates_method_replays_and_incomplete(client):
    def saved(evaluation_id, run_id, method, value, created, *, replay=False, incomplete=False):
        output_hash = f"output-{run_id}"
        record = {"evaluation_id": evaluation_id, "auto_evaluation_version": auto_evaluation.AUTO_REPORT_VERSION,
            "protocol_version": "P04-graded-v2", "run_id": run_id, "created_at": created,
            "reference_version": "ref-A", "reference_identity": {"reference_hash": "rh-A"},
            "source_identity": {"dataset_id": "ds-A", "dataset_hash": "dh-A", "scenario_id": "S04", "output_hash": output_hash},
            "annotation_mode": "strict", "execution_status": "completed",
            "generation_identity": {"method": method, "provider": "mock", "model": "m1", "config_hash": f"cfg-{method}",
                                     "method_version": "v1", "prompt_version": "p1"},
            "evaluator_identity": {"extraction_provider": "provider_a", "extraction_model": "e1", "extraction_config_hash": "ec1",
                                   "judgment_provider": "provider_a", "judgment_model": "e2", "judgment_config_hash": "ec2"},
            "evaluator_versions": {"ef_judgment": "v2", "judgment_prompt": "p2"},
            "cache_provenance": {"replay_mode": "OFFLINE_CACHED_RESPONSES"} if replay else {},
            "score": {"annotation_status": "incomplete" if incomplete else "complete",
                      "metrics": {"GC": {"value": value, "numerator": 3, "denominator": 3, "status": "complete"}}}}
        put_json("auto_evaluations_v2", evaluation_id, record)
        put_json("graded_annotations_v2", f"annotation_{run_id[-16:]}", {"annotation_id": f"annotation_{run_id[-16:]}",
            "run_id": run_id, "output_hash": output_hash, "reference_hash": "rh-A", "annotation_status": "complete",
            "annotation_mode": "strict", "submitted_at": created})
    saved("autoeval_0000000000000001", "run_0000000000000001", "B1", 1.0, "2026-01-01T00:00:00Z")
    saved("autoeval_0000000000000002", "run_0000000000000002", "B2", 0.0, "2026-01-02T00:00:00Z")
    saved("autoeval_0000000000000003", "run_0000000000000001", "B1", 1.0, "2026-01-03T00:00:00Z", replay=True)
    saved("autoeval_0000000000000004", "run_0000000000000004", "B1", 0.0, "2026-01-04T00:00:00Z", incomplete=True)
    saved("autoeval_0000000000000005", "run_0000000000000005", "B3", 1.0, "2026-01-05T00:00:00Z")
    retro = get_json("auto_evaluations_v2", "autoeval_0000000000000005")
    retro.update(status="RETROSPECTIVE_DEV_ONLY", data_eligibility="RETROSPECTIVE_DEV_ONLY")
    put_json("auto_evaluations_v2", "autoeval_0000000000000005", retro)
    response = client.get("/api/evaluations/graded/auto-reports/summary", headers={"X-Evaluator-Key": "fixture-secret"})
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["replay_report_count_excluded"] == 1
    assert report["retrospective_dev_only_report_count_excluded"] == 1
    assert all(row["scenario_id"] != "S04" or row["method"] != "B3" for row in report["by_scenario"])
    b1 = next(row for row in report["by_scenario"] if row["method"] == "B1")
    b2 = next(row for row in report["by_scenario"] if row["method"] == "B2")
    assert b1["selected_evaluation_count"] == 2 and b1["historical_evaluation_count"] == 0
    assert b1["metrics"]["GC"]["n_auto_valid"] == 1 and b1["metrics"]["GC"]["auto_mean"] == 1.0
    assert b1["incomplete_profile_count"] == 1
    assert b2["metrics"]["GC"]["auto_mean"] == 0.0
