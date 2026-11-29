"""Contract, generation isolation, dynamic planning, and evaluator boundary tests."""
import importlib
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.v2.schemas import Action
from app.storage import get_json, list_json, put_json


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("GENERATION_PROVIDER", "mock")
    monkeypatch.setenv("GENERATION_TEMPERATURE", "0")
    monkeypatch.setenv("EVALUATOR_API_KEY", "test-evaluator")
    return TestClient(importlib.import_module("app.main").app)


AUTH = {"X-Evaluator-Key": "test-evaluator"}
CSV = """Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country
1,A,Alpha,10,2011-01-10,2,1,UK
2,A,Alpha,20,2011-02-10,2,1,UK
3,B,Beta,30,2011-03-10,2,,UK
4,B,Beta,10,2011-03-11,2,2,France
C5,B,Beta,-2,2011-03-12,2,2,France
6,B,Beta,-1,2011-03-12,2,2,France
"""


def setup(client, kind="trend", group="month", comparison=False, scenario_id="S03"):
    up = client.post("/api/datasets/upload", files={"file": ("retail.csv", CSV, "text/csv")})
    assert up.status_code == 200, up.text
    spec = {"scenario_id": scenario_id, "question_id": "Q003", "question": "What was the monthly Gross Positive Sales Value trend during Q1 2011?",
            "question_type": kind, "role_goal": "Understand sales movements", "scope": {
                "analysis_period": {"start": "2011-01-01", "end": "2011-03-31"},
                "permitted_groupings": ["none", "month", "country", "product"]},
            "preparation": {"kpi_ids": ["KPI01", "KPI04"], "group_by": group}}
    if comparison:
        spec["scope"].update(analysis_period={"start": "2011-03-01", "end": "2011-03-31"}, comparison_enabled=True,
                             comparison_period={"start": "2011-02-01", "end": "2011-02-28"})
    body = {"dataset_id": up.json()["dataset_id"], "generation_scenario": spec}
    res = client.post("/api/analytics", json=body)
    assert res.status_code == 200, res.text
    return res.json()["analytical_snapshot"], body


def reference(client, snap, view=None, **updates):
    view = view or snap["queryable_views"][0]["view_ref"]
    body = {"snapshot_id": snap["identity"]["snapshot_id"], "scenario_id": snap["identity"]["scenario_id"],
            "expected_facts": [{"fact_id": "EF01", "statement": "January gross=20", "weight": 3, "evidence_refs": [view]},
                               {"fact_id": "EF02", "statement": "March gross=80", "weight": 1, "evidence_refs": [view]}],
            "annotation_metadata": {"private_note": "EVALUATOR_SENTINEL"}, **updates}
    response = client.put("/api/evaluations/references/" + body["snapshot_id"], json=body, headers=AUTH)
    assert response.status_code == 200, response.text
    return body


def test_snapshot_tables_and_no_evaluator_leak(client):
    snap, body = setup(client)
    from copy import deepcopy
    from app.v2.analytics import digest
    canonical = deepcopy(snap)
    snapshot_hash = canonical["provenance"].pop("snapshot_hash")
    assert digest(canonical) == snapshot_hash  # Wire response preserves the frozen representation.
    rows = snap["queryable_views"][0]["rows"]
    assert [r["KPI01"] for r in rows] == [20, 40, 80]
    assert [r["KPI04"] for r in rows] == [10, 20, 40]
    assert snap["identity"]["schema_version"] == "2.0"
    assert "evaluation_reference" not in json.dumps(snap)
    assert "derived_patterns" not in json.dumps(snap)
    assert "direction" not in json.dumps(snap["queryable_views"])
    reference(client, snap)
    for method in ("B1", "B2", "B3"):
        res = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": method})
        assert res.status_code == 200, res.text
        run = res.json()
        assert "EVALUATOR_SENTINEL" not in json.dumps(run)
        assert "expected_facts" not in json.dumps(run)
        assert run["is_mock"] and not run["factual_verification_performed"]
        if method == "B1":
            assert "selected_facts" not in run["generation_input"]
        if method == "B2":
            assert len(run["candidate_facts"]) > len(run["selected_fact_ids"])
            assert len(run["selected_fact_ids"]) == 8
        if method == "B3":
            assert [s["action"]["tool"] for s in run["operation_history"]] == ["aggregate_kpi", "finish"]
    assert client.get("/api/evaluations/references/" + snap["identity"]["snapshot_id"]).status_code == 403
    assert client.get("/api/snapshots/" + snap["identity"]["snapshot_id"]).json() == snap


@pytest.mark.parametrize("where", ["top", "scenario", "scope", "period", "prep"])
def test_generation_rejects_evaluator_fields(client, where):
    _, body = setup(client)
    targets = {"top": body, "scenario": body["generation_scenario"], "scope": body["generation_scenario"]["scope"],
               "period": body["generation_scenario"]["scope"]["analysis_period"], "prep": body["generation_scenario"]["preparation"]}
    targets[where]["expected_facts"] = ["gold"]
    assert client.post("/api/analytics", json=body).status_code == 422


def test_b2_reproducible_and_b1_no_interpretation(client):
    snap, _ = setup(client, comparison=True, group="none")
    sid = snap["identity"]["snapshot_id"]
    runs = [client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": "B2", "config": {"top_n": 3}}).json() for _ in range(2)]
    assert runs[0]["candidate_facts"] == runs[1]["candidate_facts"]
    assert len(runs[0]["selected_fact_ids"]) == 3
    assert any(f["category"] == "cross_signal" for f in runs[0]["candidate_facts"])
    direct = client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": "B1"}).json()
    assert all(v["group_by"] != "comparison" for v in direct["generation_input"]["tables"])
    assert client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": "M1"}).status_code == 422


def test_planner_observes_and_replans(client, monkeypatch):
    snap, _ = setup(client, kind="ranking", group="country")
    from app.v2 import generation
    observations = []
    def planner(provider, observation):
        observations.append(observation)
        views = observation["state"]["tables"]
        if not views:
            return Action(tool="aggregate_kpi", arguments={"kpi_ids": ["KPI01"], "group_by": "country"}), {}
        if "ranking" not in views[-1]:
            return Action(tool="rank_table", arguments={"table_ref": views[-1]["view_ref"], "kpi_id": "KPI01", "top_k": 1}), {}
        assert views[-1]["rows"][0]["group"] == "UK"
        return Action(tool="finish", arguments={}), {}
    monkeypatch.setattr(generation, "plan", planner)
    out = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B3"})
    assert out.status_code == 200, out.text
    assert len(observations) == 3
    assert observations[1]["state"]["tables"][0]["rows"][0]["group"] == "France"
    assert observations[2]["history"][-1]["action"]["tool"] == "rank_table"
    trace = out.json()["experiment_trace"]
    assert len(trace["requests"]) == 4  # three B3 planner calls plus final realization
    assert trace["requests"][0]["input"] == observations[0]
    assert trace["requests"][0]["input_volume"]["row_count"] == 0
    assert trace["requests"][1]["input"]["state"]["tables"][0]["rows"][0]["group"] == "France"
    assert trace["requests"][1]["tool_result"]["rows"][0]["group"] == "UK"


def test_generation_resource_ledger_counts_every_b3_call_once_and_marks_unknown_budgets():
    from app.v2.generation import _generation_usage_ledger, _trace_input_volume

    repeated_prompt = {"stage": "planner", "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                       "logical_calls": 1, "http_attempts": 2, "retries": 1}
    requests = [{**repeated_prompt, "request_id": f"req-{i}"} for i in range(3)]
    requests.append({"stage": "final_realization", "usage": {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
                     "logical_calls": 1, "http_attempts": 1, "retries": 0, "request_id": "final"})
    ledger = _generation_usage_ledger(requests, {"max_steps": 3}, "run_fixture", "B3")
    assert (ledger["logical_calls"], ledger["actual_http_attempts"], ledger["retries"]) == (4, 7, 3)
    assert (ledger["prompt_tokens"], ledger["completion_tokens"], ledger["total_tokens"]) == (50, 11, 61)
    assert ledger["configured_run_budget"]["max_provider_calls"] == 4
    assert ledger["configured_run_budget"]["max_tokens"] is None

    table = {"view_ref": "VIEW01", "rows": [{"group": "A"}, {"group": "B"}]}
    volume = _trace_input_volume({"state": {"tables": [table]}, "history": [{"result": {"tables": [table], "currency": "£"}}]})
    assert volume["row_count"] == 4
    assert volume["unique_table_rows"] == 2
    assert volume["repeated_context_row_occurrences"] == 2
    assert volume["serialized_input_utf8_bytes"] > volume["serialized_input_characters"]


def test_planner_contract_empty_tables_requires_analytics_before_ranking():
    from app.v2.generation import PLANNER_RULES_VERSION, _planner_contract, _planner_prompt
    observation = {"scenario": {"question_type": "ranking", "preparation": {"kpi_ids": ["KPI01"], "group_by": "country"}},
                   "state": {"scope": {"permitted_groupings": ["none", "country"], "comparison_enabled": False}, "tables": []},
                   "history": [], "remaining_steps": 8}
    contract = _planner_contract(observation)
    actions = {action["tool"]: action for action in contract["available_actions"]}
    assert contract["version"] == PLANNER_RULES_VERSION
    assert contract["rankable_tables"] == []
    assert actions["rank_table"]["allowed"] is False
    assert "aggregate_kpi first" in actions["rank_table"]["constraints"]
    assert actions["aggregate_kpi"]["constraints"]["group_by"] == ["none", "country"]
    prompt_input = json.loads(_planner_prompt(observation).split("\n", 1)[1])
    assert prompt_input["planner_contract"] == contract


def test_planner_contract_lists_existing_compatible_ranking_references():
    from app.v2.generation import _planner_contract, _planner_prompt
    observation = {"scenario": {"question_type": "ranking", "preparation": {"kpi_ids": ["KPI01"], "group_by": "country"}},
                   "state": {"scope": {"permitted_groupings": ["none", "country"], "comparison_enabled": False},
                             "tables": [
                                 {"view_ref": "view_country", "group_by": "country", "kpi_ids": ["KPI01", "KPI04"]},
                                 {"view_ref": "view_total", "group_by": "none", "kpi_ids": ["KPI01"]},
                                 {"view_ref": "view_comparison", "group_by": "comparison", "kpi_ids": ["KPI01"]},
                             ]},
                   "history": [], "remaining_steps": 7}
    contract = _planner_contract(observation)
    actions = {action["tool"]: action for action in contract["available_actions"]}
    assert actions["rank_table"]["allowed"] is True
    assert actions["rank_table"]["table_refs"] == ["view_country"]
    assert contract["rankable_tables"] == [{"table_ref": "view_country", "group_by": "country", "kpi_ids": ["KPI01", "KPI04"]}]
    prompt_input = json.loads(_planner_prompt(observation).split("\n", 1)[1])
    assert "view_country" in json.dumps(prompt_input["planner_contract"])
    assert "view_comparison" not in json.dumps(prompt_input["planner_contract"]["rankable_tables"])


@pytest.mark.parametrize("method", ["B1", "B2"])
def test_s02_provider_incomplete_runs_keep_failure_diagnostics(client, monkeypatch, method):
    from fastapi import HTTPException
    from app.providers.provider_a import ProviderA
    snap, _ = setup(client, kind="comparison", group="none", comparison=True, scenario_id="S02")
    monkeypatch.setenv("GENERATION_PROVIDER", "provider_a")
    monkeypatch.setenv("MISTRAL_MODEL", "ministral-14b-2512")
    monkeypatch.setenv("GENERATION_MAX_OUTPUT_TOKENS", "700")
    def incomplete(self, prompt, payload):
        raise HTTPException(502, detail={"code": "LLM_INCOMPLETE_RESPONSE", "provider": "provider_a",
                                         "model": "ministral-14b-2512", "failed_stage": "completion_status",
                                         "finish_reason": "length", "usage": {"prompt_tokens": 900, "completion_tokens": 700, "total_tokens": 1600}})
    monkeypatch.setattr(ProviderA, "generate", incomplete)
    response = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": method})
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail["finish_reason"] == "length" and detail["usage"]["completion_tokens"] == 700
    failed = client.get("/api/summaries/runs/" + detail["run_id"]).json()
    assert failed["status"] == "failed" and failed["error_code"] == "LLM_INCOMPLETE_RESPONSE"
    assert failed["error_diagnostics"]["model"] == "ministral-14b-2512"
    if method == "B2":
        assert 0 < len(failed["selected_fact_ids"]) <= 8
        assert len(failed["selected_fact_ids"]) <= len(failed["candidate_facts"])


def test_s04_b3_failure_after_two_operations_is_diagnostic_and_failed(client, monkeypatch):
    from fastapi import HTTPException
    from app.providers.base import ProviderResult
    snap, _ = setup(client, kind="ranking", group="country", scenario_id="S04")
    class FailingMistral:
        name = "provider_a"
        def generate(self, prompt, payload):
            if "constrained retail analytical planner" not in prompt:
                raise HTTPException(502, detail={"code": "LLM_INVALID_RESPONSE", "provider": self.name,
                                                 "model": "ministral-14b-2512", "failed_stage": "json_schema_validation",
                                                 "finish_reason": "stop", "usage": {"prompt_tokens": 2000, "completion_tokens": 29, "total_tokens": 2029},
                                                 "validation_errors": [{"type": "JSONDecodeError"}]})
            observation = json.loads(prompt.split("\n", 1)[1])
            views = observation["state"]["tables"]
            action = (Action(tool="aggregate_kpi", arguments={"kpi_ids": ["KPI01"], "group_by": "country"}) if not views else
                      Action(tool="rank_table", arguments={"table_ref": views[-1]["view_ref"], "kpi_id": "KPI01", "top_k": 3}) if "ranking" not in views[-1] else
                      Action(tool="finish", arguments={}))
            return ProviderResult(self.name, "ministral-14b-2512", action.model_dump_json(), [], action.model_dump_json(),
                                  {"temperature": 0, "max_output_tokens": 700}, {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130}, "stop")
    from app.v2 import generation
    monkeypatch.setattr(generation, "get_provider", lambda: FailingMistral())
    response = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B3"})
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail["failed_stage"] == "json_schema_validation"
    run = client.get("/api/summaries/runs/" + detail["run_id"]).json()
    assert run["status"] == "failed" and run["operation_count"] == 2
    assert run["error_diagnostics"]["usage"]["completion_tokens"] == 29
    assert run["operation_history"][-1]["status"] == "success"
    assert run["error_diagnostics"]["finish_reason"] == "stop"


def test_planner_429_diagnostic_is_saved_on_run_and_operation_trace(client, monkeypatch):
    from types import SimpleNamespace
    from app.storage import list_json
    snap, _ = setup(client, kind="ranking", group="country", scenario_id="S04")
    monkeypatch.setenv("GENERATION_PROVIDER", "provider_a")
    monkeypatch.setenv("MISTRAL_API_KEY", "test-not-real-key")
    monkeypatch.setenv("MISTRAL_MODEL", "ministral-14b-2512")
    from app.providers import provider_a
    from app.providers.request_limiter import MistralRequestLimiter
    monkeypatch.setattr(provider_a, "_SHARED_REQUEST_LIMITER", MistralRequestLimiter(min_interval_seconds=0))
    calls = []

    class RateLimitError(Exception):
        body = {"code": "rate_limit_exceeded", "message": "Too many tokens"}
        response = SimpleNamespace(status_code=429, text='{"code":"rate_limit_exceeded"}', headers={
            "Retry-After": "17", "x-ratelimit-remaining-tokens": "0", "x-request-id": "req-run-429"})

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0

        class Chat:
            class Completions:
                @staticmethod
                def create(**kwargs):
                    calls.append(kwargs)
                    raise RateLimitError()
            completions = Completions()
        chat = Chat()

    import sys
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=Client))
    response = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B3"})
    assert response.status_code == 429 and len(calls) == 1
    detail = response.json()["detail"]
    run = client.get("/api/summaries/runs/" + detail["run_id"]).json()
    diagnostic_id = run["error_diagnostics"]["local_diagnostic_id"]
    assert run["error_diagnostics"]["status"] == 429
    assert run["error_diagnostics"]["provider_error_body"]["code"] == "rate_limit_exceeded"
    assert run["error_diagnostics"]["headers"]["retry-after"] == "17"
    op = run["operation_history"][0]
    assert op["diagnostics"]["local_diagnostic_id"] == diagnostic_id
    assert op["request_trace"]["local_diagnostic_id"] == diagnostic_id
    assert op["request_trace"]["http_attempts"] == 1
    assert op["request_trace"]["request_timing"]["actual_http_attempts"] == 1
    assert op["request_trace"]["request_timing"]["request_started_at"]
    assert run["experiment_trace"]["http_attempts"] == 1
    assert run["experiment_trace"]["token_usage_status"] == "unknown"
    saved = [item for item in list_json("provider_diagnostics") if item["diagnostic_id"] == diagnostic_id]
    assert len(saved) == 1 and saved[0]["request_id"] == "req-run-429"


@pytest.mark.parametrize("method", ["B1", "B2", "B3"])
def test_all_methods_accept_valid_provider_output_after_preparation(client, monkeypatch, method):
    from app.providers.base import ProviderResult
    from app.v2 import generation
    snap, _ = setup(client, kind="ranking", group="country", scenario_id="S04")
    class ValidProvider:
        name = "provider_a"
        def generate(self, prompt, payload):
            visible = generation.visible_refs(payload)
            ref = sorted(visible)[0]
            summary = "Top country sales are shown in the prepared evidence."
            return ProviderResult(self.name, "ministral-14b-2512", summary,
                                  [{"text": summary, "supporting_refs": [ref]}],
                                  json.dumps({"summary": summary, "claims": [{"text": summary, "supporting_refs": [ref]}]}),
                                  {"temperature": 0, "max_output_tokens": 700}, {"prompt_tokens": 300, "completion_tokens": 24, "total_tokens": 324}, "stop")
        def generate_planner(self, prompt):
            observation = json.loads(prompt.split("\n", 1)[1])
            views = observation["state"]["tables"]
            action = (Action(tool="aggregate_kpi", arguments={"kpi_ids": ["KPI01"], "group_by": "country"}) if not views else
                      Action(tool="rank_table", arguments={"table_ref": views[-1]["view_ref"], "kpi_id": "KPI01", "top_k": 3}) if "ranking" not in views[-1] else
                      Action(tool="finish", arguments={}))
            raw = action.model_dump_json()
            return ProviderResult(self.name, "ministral-14b-2512", raw, [], raw,
                                  {"temperature": 0, "max_output_tokens": 700}, {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}, "stop")
    monkeypatch.setattr(generation, "get_provider", lambda: ValidProvider())
    response = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": method})
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["method"] == method and run["status"] == "completed"
    assert run["claims"][0]["supporting_refs"]
    assert run["answer_contract"]["version"] == "p04-shared-answer-contract-v2-verbatim-claim-proposals"
    assert run["prompt_version"] == "question-summary-v2.5-casebook16-calendar-day-rates"
    assert run["final_request_trace"]["prompt_version"] == run["prompt_version"]
    assert "exact, verbatim substring" in run["prompt"] and "Do not rewrite" in run["prompt"]
    assert run["prompt"] == generation.build_writer_prompt(run["generation_input"])
    assert run["claims"][0]["text"] == run["summary"]
    assert run["summary"][run["claims"][0]["start"]:run["claims"][0]["end"]] == run["claims"][0]["text"]
    assert run["claim_validation"]["evidence_support_assessed"] is False
    assert "expected_facts" not in run["prompt"] and "qualification_assessments" not in run["prompt"]
    assert run["generation_input"]["baseline_preparation"].startswith({"B1": "Directly", "B2": "Use this run's question-focused", "B3": "Use the allowlisted"}[method])
    if method == "B3":
        assert run["operation_count"] == 2
        assert run["operation_history"][-1]["action"]["tool"] == "finish"


def test_invalid_provider_claim_is_preserved_as_proposal_and_excluded_from_validated_claims(client, monkeypatch):
    from app.providers.base import ProviderResult
    from app.v2 import generation
    snap, _ = setup(client)
    class InvalidReferenceProvider:
        name = "provider_a"
        def generate(self, prompt, payload):
            return ProviderResult(self.name, "ministral-14b-2512", "A generated statement.",
                                  [{"text": "A generated statement.", "supporting_refs": ["unseen-ref"]}],
                                  "output", {"temperature": 0, "max_output_tokens": 700}, None, "stop")
    monkeypatch.setattr(generation, "get_provider", lambda: InvalidReferenceProvider())
    response = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B1"})
    assert response.status_code == 200
    run = response.json()
    assert run["status"] == "completed" and run["summary"] == "A generated statement."
    assert run["claim_proposals"][0]["supporting_refs"] == ["unseen-ref"]
    assert run["claims"] == []
    assert run["claim_validation"]["status"] == "partial"
    assert run["claim_validation"]["errors"][0]["type"] == "unknown_reference"
    assert run["claim_validation"]["bindings"][0]["status"] == "bound"
    assert run["claim_validation"]["bindings"][0]["reference_ids_valid"] is False


@pytest.mark.parametrize("summary,quote,expected_status,expected_reason", [
    ("**UK** sales were GBP 22,416.49.", "**UK** sales were GBP 22,416.49.", "bound", None),
    ("UK sales were GBP 22,416.49.", "Rank 1: UK sales were GBP 22,416.49.", "failed", "not_verbatim_in_summary"),
    ("UK sales were GBP 22,416.49.", "UK sales were GBP 22,416.50.", "failed", "not_verbatim_in_summary"),
    ("March 2011 UK sales were GBP 22,416.49.", "March 2010 UK sales were GBP 22,416.49.", "failed", "not_verbatim_in_summary"),
    ("UK sales were GBP 22,416.49.", "UK sales were USD 22,416.49.", "failed", "not_verbatim_in_summary"),
    ("UK sales were GBP 22,416.49. UK sales were GBP 22,416.49.", "UK sales were GBP 22,416.49.", "unresolved", "ambiguous_exact_quote"),
], ids=["markdown-verbatim", "paraphrase-prefix", "changed-number", "changed-period", "changed-unit", "ambiguous-quote"])
def test_exact_claim_binder_accepts_only_unique_verbatim_quotes(summary, quote, expected_status, expected_reason):
    from app.v2.generation import _bind_claim_proposals
    proposal = {"text": quote, "supporting_refs": ["view-1"]}
    accepted, validation = _bind_claim_proposals(summary, [proposal], {"view-1"})
    binding = validation["bindings"][0]
    assert binding["status"] == expected_status
    assert binding.get("reason") == expected_reason
    assert validation["evidence_support_assessed"] is False
    if expected_status == "bound":
        span = binding["source_span"]
        assert summary[span["start"]:span["end"]] == quote
        assert accepted[0]["start"] == span["start"] and accepted[0]["end"] == span["end"]
    else:
        assert accepted == []
        assert validation["rejected_claim_indexes"] == [0]
        assert validation["proposal_count"] == 1
        assert validation["bindings"][0]["raw_claim_text"] == quote


def test_valid_reference_id_does_not_claim_evidence_support():
    from app.v2.generation import _bind_claim_proposals
    accepted, validation = _bind_claim_proposals("Unsupported but literal assertion.",
        [{"text": "Unsupported but literal assertion.", "supporting_refs": ["view-1"]}], {"view-1"})
    assert accepted and validation["bindings"][0]["reference_ids_valid"] is True
    assert validation["bindings"][0]["evidence_support_assessed"] is False
    assert "supports_claim" not in validation["bindings"][0]


def test_paraphrased_provider_proposal_is_retained_as_binding_failure(client, monkeypatch):
    from app.providers.base import ProviderResult
    from app.v2 import generation
    snap, _ = setup(client)
    class ParaphraseProvider:
        name = "provider_a"
        def generate(self, prompt, payload):
            ref_id = sorted(generation.visible_refs(payload))[0]
            summary = "UK sales were GBP 22,416.49."
            proposal = "Rank 1 UK sales amounted to GBP 22,416.49."
            return ProviderResult(self.name, "mock-offline", summary,
                [{"text": proposal, "supporting_refs": [ref_id]}], "raw provider response",
                {"temperature": 0, "max_output_tokens": 700}, None, "stop")
    monkeypatch.setattr(generation, "get_provider", lambda: ParaphraseProvider())
    response = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B1"})
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["raw_output"] == "raw provider response"
    assert run["claim_proposals"] == [{"text": "Rank 1 UK sales amounted to GBP 22,416.49.", "supporting_refs": run["claim_proposals"][0]["supporting_refs"]}]
    assert run["claim_validation"]["bindings"][0]["status"] == "failed"
    assert run["claim_validation"]["bindings"][0]["reason"] == "not_verbatim_in_summary"
    assert run["claim_validation"]["errors"][0]["type"] == "not_verbatim_in_summary"
    assert run["claims"] == []
    assert run["claim_refs_validated"] is True


def test_s05_catalogue_scope_is_frozen_and_preparable(client):
    catalogue = client.get("/api/scenarios").json()
    scenario = next(s for s in catalogue["scenarios"] if s["scenario_id"] == "S05")
    assert scenario["preparable"] and scenario["scope_locked"]
    assert scenario["scope"]["analysis_period"] == {"start": "2011-01-01", "end": "2011-01-30"}
    assert scenario["scope"]["comparison_period"] == {"start": "2010-12-02", "end": "2010-12-31"}
    up = client.post("/api/datasets/upload", files={"file": ("retail.csv", CSV, "text/csv")})
    response = client.post("/api/experiments/prepare", json={"dataset_id": up.json()["dataset_id"],
                                                               "scenario_id": "S05", "catalogue_hash": catalogue["catalogue_hash"]})
    assert response.status_code == 200, response.text
    assert response.json()["analytical_snapshot"]["frozen_scope"] == scenario["scope"]


@pytest.mark.parametrize("action,code", [
    ({"tool": "filter_scope", "arguments": {"period": {"start": "2010-01-01", "end": "2011-03-31"}}}, "SCOPE_EXPANSION"),
    ({"tool": "aggregate_kpi", "arguments": {"kpi_ids": ["KPI01"], "python": "bad"}}, "INVALID_TOOL_ARGUMENTS"),
    ({"tool": "rank_table", "arguments": {"table_ref": "gold", "kpi_id": "KPI01"}}, "UNKNOWN_TABLE_REF"),
])
def test_tools_reject_and_persist_failure(client, monkeypatch, action, code):
    snap, _ = setup(client)
    from app.v2 import generation
    monkeypatch.setattr(generation, "plan", lambda *args: (Action.model_validate(action), {}))
    res = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B3"})
    assert res.status_code == 422, res.text
    failure = res.json()["detail"]
    assert failure["code"] == code
    run = client.get("/api/summaries/runs/" + failure["run_id"]).json()
    assert run["status"] == "failed" and run["operation_history"][-1]["status"] == "error"


def test_max_steps_and_no_progress(client, monkeypatch):
    snap, _ = setup(client)
    from app.v2 import generation
    monkeypatch.setattr(generation, "plan", lambda *args: (Action(tool="aggregate_kpi", arguments={"kpi_ids": ["KPI01"]}), {}))
    sid = snap["identity"]["snapshot_id"]
    for config, reason in [({"max_steps": 1}, "max_steps"), ({"max_steps": 8}, "no_progress")]:
        out = client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": "B3", "config": config}).json()
        assert out["status"] == "partial" and out["finish_reason"] == reason


def test_source_and_snapshot_mutation_detected(client):
    snap, _ = setup(client)
    from app.storage import base_dir
    path = base_dir() / "datasets" / (snap["identity"]["dataset_id"] + ".csv")
    path.write_text(path.read_text().replace("Alpha", "Changed"))
    out = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B1"})
    assert out.status_code == 409
    snap["generation_scenario"]["question"] = "changed"
    put_json("snapshots_v2", snap["identity"]["snapshot_id"], snap)
    assert client.get("/api/snapshots/" + snap["identity"]["snapshot_id"]).status_code == 409


def test_benchmark_and_independent_annotations(client):
    snap, _ = setup(client)
    ref = reference(client, snap)
    bench = client.post("/api/benchmarks/run", json={"snapshot_id": snap["identity"]["snapshot_id"]})
    assert bench.status_code == 200, bench.text
    bench = bench.json()
    assert [r["method"] for r in bench["runs"]] == ["B1", "B2", "B3"]
    assert not bench["final_score_eligible"]
    assert client.put("/api/evaluations/references/" + ref["snapshot_id"], json=ref, headers=AUTH).status_code == 409
    annotation = {"run_id": bench["runs"][0]["run_id"], "annotator_id": "A1", "segmentation_complete": True,
                  "claims": [{"claim_id": "C1", "text": "January=20", "label": "Supported", "numerical_correct": True},
                             {"claim_id": "C2", "text": "March=90", "label": "Contradicted", "numerical_correct": False},
                             {"claim_id": "C3", "text": "Promotion caused growth", "label": "Unsupported"}],
                  "expected_fact_coverage": {"EF01": True, "EF02": False}, "required_qualification_coverage": {},
                  "question_relevance": 3, "scope_fidelity": True}
    out = client.post("/api/evaluations/annotations", json=annotation, headers=AUTH)
    assert out.status_code == 200, out.text
    metrics = out.json()["metrics"]
    assert metrics["supported_claim_precision"] == pytest.approx(1/3)
    assert metrics["unsupported_claim_rate"] == pytest.approx(1/3)
    assert metrics["importance_weighted_coverage"] == .75
    assert metrics["numerical_correctness"] == .5
    assert metrics["qualification_coverage"] is None
    annotation.update(annotator_id="A2", question_relevance=4)
    assert client.post("/api/evaluations/annotations", json=annotation, headers=AUTH).status_code == 200
    workspace = client.get("/api/evaluations/" + bench["benchmark_run_id"], headers=AUTH).json()
    assert workspace["metrics"]["status"] == "pilot_not_frozen"
    assert workspace["pilot_agreement"][0]["aligned_label_agreement"] == 1
    report = client.get("/api/evaluations/reports/summary", headers=AUTH).json()
    assert report["by_method_and_question_type"][0]["method"] == "B1"
    assert report["by_method_and_question_type"][0]["metrics"]["importance_weighted_coverage"] == .75


def test_heldout_requires_freeze_and_access(client):
    snap, _ = setup(client)
    reference(client, snap, split="HELD-OUT")
    out = client.post("/api/benchmarks/run", json={"snapshot_id": snap["identity"]["snapshot_id"]})
    assert out.status_code == 409
    assert client.post("/api/evaluations/protocols", json={}).status_code == 403
    assert client.get("/api/v1/snapshots/snap_0000000000000000").status_code == 403


def test_real_provider_b_planning_transport(client, monkeypatch):
    from app.providers import provider_b
    snap, _ = setup(client)
    monkeypatch.setenv("GENERATION_PROVIDER", "provider_b")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    original = httpx.Client
    prompts = []
    view_ref = None
    def handler(request):
        nonlocal view_ref
        prompt = json.loads(request.content)["messages"][0]["content"]
        prompts.append(prompt)
        if "constrained retail analytical planner" in prompt:
            obs = json.loads(prompt.split("\n", 1)[1])
            views = obs["state"]["tables"]
            action = {"tool": "aggregate_kpi", "arguments": {"kpi_ids": ["KPI01"], "group_by": "month"}} if not views else {"tool": "finish", "arguments": {}}
            if views:
                view_ref = views[0]["view_ref"]
            content = {"summary": json.dumps(action), "claims": []}
        else:
            content = {"summary": "January sales were GBP 20.", "claims": [{"text": "January sales were GBP 20.", "supporting_refs": [view_ref]}]}
        return httpx.Response(200, json={"model": "test-model", "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content)}}]})
    monkeypatch.setattr(provider_b.httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    out = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B3"})
    assert out.status_code == 200, out.text
    assert len(prompts) == 3
    assert out.json()["provider_calls"] == 3
    assert not out.json()["is_mock"]
    assert "evaluation_reference" not in " ".join(prompts)


def test_frozen_protocol_configuration_and_pilot_reports(client, monkeypatch):
    snap, _ = setup(client)
    protocol = {"version": "frozen-test-v1", "freeze_status": "FROZEN", "reviewed_by": "test-supervisor",
                "segmentation_guidelines": "Split every independent factual assertion into one claim.",
                "numerical_guidelines": "Compare exact values, currency, direction, periods and units.",
                "scope_guidelines": "All periods, countries and products must remain authorized."}
    out = client.post("/api/evaluations/protocols", json=protocol, headers=AUTH)
    assert out.status_code == 200, out.text
    assert client.post("/api/evaluations/protocols", json=protocol, headers=AUTH).status_code == 409
    reference(client, snap, split="HELD-OUT", freeze_status="FROZEN", protocol_version="frozen-test-v1", final_score_inclusion=True)
    sid = snap["identity"]["snapshot_id"]
    assert client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": "B1", "config": {"top_n": 2}}).status_code == 409
    monkeypatch.setenv("GENERATION_TEMPERATURE", "0.7")
    assert client.post("/api/benchmarks/run", json={"snapshot_id": sid}).status_code == 409
    monkeypatch.setenv("GENERATION_TEMPERATURE", "0")
    bench = client.post("/api/benchmarks/run", json={"snapshot_id": sid})
    assert bench.status_code == 200, bench.text
    assert not bench.json()["final_score_eligible"]  # Mock never becomes final, even under a frozen protocol.
    report = client.get("/api/evaluations/reports/summary?split=HELD-OUT&final_only=true", headers=AUTH)
    assert report.status_code == 200
    assert report.json()["by_scenario"] == []


def test_heldout_guard_cannot_be_bypassed_by_single_generation(client):
    snap, _ = setup(client)
    reference(client, snap, split="HELD-OUT")
    out = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B1"})
    assert out.status_code == 409


def test_zero_baseline_and_cancellation_semantics(client):
    snap, body = setup(client, comparison=True, group="none")
    body["generation_scenario"]["scope"]["comparison_period"] = {"start": "2010-12-01", "end": "2010-12-31"}
    body["generation_scenario"]["preparation"]["kpi_ids"] = ["KPI01", "KPI02", "KPI03"]
    out = client.post("/api/analytics", json=body)
    assert out.status_code == 200
    sid = out.json()["snapshot_id"]
    run = client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": "B2"}).json()
    comparison = next(v for v in run["generation_input"]["tables"] if v["group_by"] == "comparison")
    rows = {r["kpi_id"]: r for r in comparison["rows"]}
    assert rows["KPI01"]["current_value"] == 80
    assert rows["KPI02"]["current_value"] == 4
    assert rows["KPI03"]["current_value"] == 74
    assert all(r["percentage_change"] is None and not r["percentage_defined"] for r in rows.values())


def test_filter_scope_is_monotonic(client):
    snap, _ = setup(client, kind="ranking", group="country")
    from app.v2.tools import Runtime
    from app.v2.analytics import frozen_source
    runtime = Runtime(snap, frozen_source(snap))
    runtime.execute(Action(tool="filter_scope", arguments={"country": "France"}))
    table = runtime.execute(Action(tool="aggregate_kpi", arguments={"kpi_ids": ["KPI01"], "group_by": "country"}))
    assert table["rows"][0]["KPI01"] == 20
    with pytest.raises(Exception) as caught:
        runtime.execute(Action(tool="filter_scope", arguments={"country": "UK"}))
    assert caught.value.status_code == 422


def test_empty_annotations_denominators_and_complete_coverage(client):
    snap, _ = setup(client)
    reference(client, snap)
    sid = snap["identity"]["snapshot_id"]
    run = client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": "B1"}).json()
    body = {"run_id": run["run_id"], "annotator_id": "empty", "claims": [], "segmentation_complete": True,
            "expected_fact_coverage": {"EF01": False, "EF02": False}, "required_qualification_coverage": {},
            "question_relevance": 1, "scope_fidelity": False}
    out = client.post("/api/evaluations/annotations", json=body, headers=AUTH)
    assert out.status_code == 200
    assert out.json()["metrics"]["supported_claim_precision"] is None
    assert out.json()["metrics"]["importance_weighted_coverage"] == 0
    body["expected_fact_coverage"].pop("EF02")
    assert client.post("/api/evaluations/annotations", json=body, headers=AUTH).status_code == 422


def test_failed_planner_output_is_logged(client, monkeypatch):
    snap, _ = setup(client)
    from app.v2 import generation
    def broken(*args):
        raise RuntimeError("sensitive-internal-message")
    monkeypatch.setattr(generation, "plan", broken)
    out = client.post("/api/summaries/generate", json={"snapshot_id": snap["identity"]["snapshot_id"], "method": "B3"})
    assert out.status_code == 500
    assert "sensitive-internal-message" not in out.text
    run_id = out.json()["detail"]["run_id"]
    assert get_json("runs_v2", run_id)["operation_history"][0]["status"] == "error"


def test_generation_openapi_and_scenario_catalogue(client):
    snap, _ = setup(client)
    schemas = client.get("/openapi.json").json()
    assert schemas["paths"]["/api/summaries/generate"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("RunResponse")
    catalogue = client.get("/api/scenarios").json()
    assert next(s for s in catalogue["scenarios"] if s["scenario_id"] == "S03")["question_id"] == "Q003"
    assert "expected_facts" not in json.dumps(catalogue)


def test_catalogue_exists_before_any_snapshot(client):
    body = client.get("/api/scenarios").json()
    from app.v2.analytics import digest
    assert digest(body["scenarios"]) == body["catalogue_hash"]
    assert [s["scenario_id"] for s in body["scenarios"]] == (
        [f"S{i:02}" for i in range(1, 6)] + [f"D{i:02}" for i in range(1, 11)] + [f"H{i:02}" for i in range(1, 7)])
    cases = {s["scenario_id"]: s for s in body["scenarios"]}
    assert all(cases[f"D{i:02}"]["preparable"] for i in range(1, 11))
    assert all(not cases[f"H{i:02}"]["preparable"] for i in range(1, 7))
    s05 = cases["S05"]
    assert s05["scenario_id"] == "S05" and s05["preparable"] and s05["scope_locked"]
    assert s05["scope"]["analysis_period"] == {"start": "2011-01-01", "end": "2011-01-30"}
    assert s05["scope"]["comparison_period"] == {"start": "2010-12-02", "end": "2010-12-31"}
    assert s05["preparation"]["kpi_ids"] == ["KPI01", "KPI04"]
    assert s05["question_type"] == "mixed_signal"
    assert s05["question"] == "Did Gross Positive Sales Value and Units Sold move in the same direction over the selected comparison periods?"
    assert "expected_facts" not in json.dumps(body)


def test_s05_prepare_snapshot_generation_and_evaluation_workflow(client):
    # Isolated plumbing fixture; the frozen scope itself was profiled from the uploaded real dataset.
    s05_csv = """Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country
1,A,Alpha,10,2010-12-15,2,1,UK
2,A,Alpha,20,2011-01-15,2,1,UK
"""
    uploaded = client.post("/api/datasets/upload", files={"file": ("retail.csv", s05_csv, "text/csv")}).json()
    cat = client.get("/api/scenarios").json()
    prepared = client.post("/api/experiments/prepare", json={"dataset_id": uploaded["dataset_id"],
        "scenario_id": "S05", "catalogue_hash": cat["catalogue_hash"]})
    assert prepared.status_code == 200, prepared.text
    snap = prepared.json()["analytical_snapshot"]
    sid = prepared.json()["snapshot_id"]
    assert snap["generation_scenario"]["scope"]["analysis_period"] == {"start": "2011-01-01", "end": "2011-01-30"}
    assert snap["generation_scenario"]["scope"]["comparison_period"] == {"start": "2010-12-02", "end": "2010-12-31"}
    assert snap["queryable_views"] == []
    fetched = client.get("/api/snapshots/" + sid)
    assert fetched.status_code == 200
    assert fetched.json()["identity"]["scenario_id"] == "S05"
    # Test-only evaluator record keeps benchmark plumbing separate from measured gold.
    reference(client, snap, view="S05-isolated-regression-fixture")

    for method in ("B1", "B2", "B3"):
        out = client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": method})
        assert out.status_code == 200, out.text
        run = out.json()
        assert run["status"] == "completed" and run["is_mock"]
        assert run["scenario_id"] == "S05"
        if method == "B1":
            assert len(run["generation_input"]["tables"]) >= 2
        elif method == "B2":
            assert run["candidate_fact_count"] > 0
        else:
            assert any(x["action"]["tool"] == "compare_periods" for x in run["operation_trace"])

    bench = client.post("/api/benchmarks/run", json={"snapshot_id": sid})
    assert bench.status_code == 200, bench.text
    assert [r["method"] for r in bench.json()["runs"]] == ["B1", "B2", "B3"]
    assert not bench.json()["final_score_eligible"]
    run_id = next(r["run_id"] for r in bench.json()["runs"] if r["method"] == "B1")
    annotation = {"run_id": run_id, "annotator_id": "S05-test", "claims": [],
                  "segmentation_complete": True, "expected_fact_coverage": {"EF01": False, "EF02": False},
                  "required_qualification_coverage": {}, "question_relevance": 3, "scope_fidelity": True}
    scored = client.post("/api/evaluations/annotations", json=annotation, headers=AUTH)
    assert scored.status_code == 200, scored.text
    assert scored.json()["metrics"]["supported_claim_precision"] is None
    assert client.get("/api/evaluations/" + bench.json()["benchmark_run_id"], headers=AUTH).status_code == 200


def test_prepare_only_freezes_and_page3_materializes(client, monkeypatch):
    upload = client.post("/api/datasets/upload", files={"file": ("retail.csv", CSV, "text/csv")}).json()
    catalogue = client.get("/api/scenarios").json()
    from app.v2 import analytics
    def forbidden(*args, **kwargs):
        raise AssertionError("Prepare must not load rows, calculate aggregates or quality signals")
    with monkeypatch.context() as patch:
        for name in ["get_dataset", "make_view", "quality_signals"]:
            patch.setattr(analytics, name, forbidden)
        out = client.post("/api/experiments/prepare", json={"dataset_id": upload["dataset_id"], "scenario_id": "S03", "catalogue_hash": catalogue["catalogue_hash"]})
    assert out.status_code == 200, out.text
    prepared = out.json()["analytical_snapshot"]
    sid = out.json()["snapshot_id"]
    assert prepared["queryable_views"] == []
    assert prepared["data_quality"] == []
    assert prepared["analytical_primitives"]["materialization"] == "deferred"
    assert prepared["generation_scenario"]["question"] == catalogue["scenarios"][2]["question"]
    for method in ["B1", "B2", "B3"]:
        res = client.post("/api/summaries/generate", json={"snapshot_id": sid, "method": method})
        assert res.status_code == 200, res.text
        run = res.json()
        assert run["snapshot_id"] == sid and run["scenario_id"] == "S03"
        assert [r["KPI01"] for r in run["generation_input"]["tables"][0]["rows"]] == [20, 40, 80]
        if method == "B1":
            assert run["candidate_fact_count"] == 0 and run["selected_facts"] == []
        elif method == "B2":
            assert run["candidate_fact_count"] > 0
            assert run["selected_facts"] == run["generation_input"]["selected_facts"]
        else:
            assert run["operation_count"] == 1
            assert run["planner_step_count"] == 2
            assert run["operation_trace"][-1]["action"]["tool"] == "finish"
    assert client.get("/api/snapshots/" + sid).json() == prepared


def test_evaluation_prepare_binds_equivalent_frozen_reference_before_generation(client):
    from app.v2.analytics import frozen_source, prepared_views

    uploaded = client.post("/api/datasets/upload", files={"file": ("retail.csv", CSV, "text/csv")}).json()
    catalogue = client.get("/api/scenarios").json()
    source_response = client.post("/api/experiments/prepare", json={"dataset_id": uploaded["dataset_id"],
        "scenario_id": "S04", "catalogue_hash": catalogue["catalogue_hash"]})
    assert source_response.status_code == 200
    source = source_response.json()["analytical_snapshot"]
    view = prepared_views(source, frozen_source(source))[0]
    fact = {"fact_id": "S04-EF01", "statement": "Reference fixture fact", "weight": 1,
            "weight_reason": "Offline integration fixture", "anchors": {"0": "Absent", "1": "Partial", "2": "Mostly", "3": "Complete"},
            "evidence_refs": [view["view_ref"]]}
    source_ref = {"protocol_version": "P04-graded-v2", "reference_version": "approved-fixture-v1",
        "scenario_id": "S04", "snapshot_id": source["identity"]["snapshot_id"],
        "dataset_hash": source["identity"]["dataset_hash"], "question_id": "Q004", "citation_policy": "all_factual",
        "expected_facts": [fact], "required_qualifications": [], "reference_status": "FROZEN", "split": "DEV",
        "provenance": {"approval": "fixture", "gold_view_ref": view["view_ref"],
                       "gold_result_hash": view["provenance"]["result_hash"]}}
    saved = client.put(f"/api/evaluations/graded/references/{source['identity']['snapshot_id']}", headers=AUTH, json=source_ref)
    assert saved.status_code == 200, saved.text

    target = client.post("/api/experiments/prepare", json={"dataset_id": uploaded["dataset_id"],
        "scenario_id": "S04", "catalogue_hash": catalogue["catalogue_hash"], "evaluation_mode": True})
    assert target.status_code == 200, target.text
    target_body = target.json()
    assert target_body["snapshot_id"] != source["identity"]["snapshot_id"]
    assert target_body["reference_readiness"]["status"] == "ready"
    assert all(target_body["reference_readiness"]["validation"]["checks"].values())
    bound_refs = [ref for ref in list_json("graded_references_v2")
                  if ref["snapshot_id"] == target_body["snapshot_id"]]
    assert len(bound_refs) == 1 and bound_refs[0]["reference_status"] == "FROZEN"
    assert bound_refs[0]["provenance"]["reference_binding"]["status"] == "APPROVED_EQUIVALENT_PRE_GENERATION"
    assert bound_refs[0]["provenance"]["reference_binding"]["source_reference"]["reference_hash"] == saved.json()["reference_hash"]
    assert not any(run.get("snapshot_id") == target_body["snapshot_id"] for run in list_json("runs_v2"))

    changed_csv = CSV + "7,C,Gamma,5,2011-03-14,10,3,Changed Country\n"
    changed_dataset = client.post("/api/datasets/upload", files={"file": ("changed.csv", changed_csv, "text/csv")}).json()
    blocked = client.post("/api/experiments/prepare", json={"dataset_id": changed_dataset["dataset_id"],
        "scenario_id": "S04", "catalogue_hash": catalogue["catalogue_hash"], "evaluation_mode": True})
    assert blocked.status_code == 200 and blocked.json()["reference_readiness"]["status"] == "blocked"
    assert "source_dataset_bytes_sha256" in blocked.json()["reference_readiness"]["differences"]
    blocked_snapshot_id = blocked.json()["snapshot_id"]
    blocked_generation = client.post("/api/summaries/generate", json={"snapshot_id": blocked_snapshot_id, "method": "B1"})
    assert blocked_generation.status_code == 409
    assert blocked_generation.json()["detail"]["code"] == "P04_REFERENCE_NOT_READY"
    assert not any(ref.get("snapshot_id") == blocked_snapshot_id for ref in list_json("graded_references_v2"))


@pytest.mark.parametrize("change,status", [({"scenario_id": "unknown"}, 404), ({"catalogue_hash": "stale"}, 409), ({"question": "override"}, 422), ({"scope": {}}, 422), ({"expected_facts": ["gold"]}, 422)])
def test_prepare_rejects_overrides_and_stale_catalogue(client, change, status):
    upload = client.post("/api/datasets/upload", files={"file": ("retail.csv", CSV, "text/csv")}).json()
    body = {"dataset_id": upload["dataset_id"], "scenario_id": "S01", "catalogue_hash": client.get("/api/scenarios").json()["catalogue_hash"], **change}
    out = client.post("/api/experiments/prepare", json=body)
    assert out.status_code == status, out.text
