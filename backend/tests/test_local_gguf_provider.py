"""Offline contract tests for the local GGUF adapter; no llama runtime or API is used."""
import importlib
import json
import re
import sys
import types
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.storage import get_json, list_json
from app.v2 import auto_pilot, generation
from test_local_gguf_render_contract import load_formatter_module, real_callback_type


@pytest.fixture(autouse=True)
def pinned_llama_formatter_api(monkeypatch):
    """Provide the pinned formatter API without installing native llama.cpp."""
    formatter_module = load_formatter_module()

    def to_chat_handler(_formatter):
        def handler(*, llama, messages, temperature=0.2, max_tokens=None,
                    seed=None, response_format=None, **_kwargs):
            # A chat handler returns a completion dictionary, never a formatter response.
            return llama.create_chat_completion(messages=messages, temperature=temperature,
                max_tokens=max_tokens, seed=seed, response_format=response_format)
        return handler

    formatter_module.chat_formatter_to_chat_completion_handler = to_chat_handler
    package = types.ModuleType("llama_cpp")
    package.__path__ = []
    package.llama_chat_format = formatter_module
    monkeypatch.setitem(sys.modules, "llama_cpp", package)
    monkeypatch.setitem(sys.modules, "llama_cpp.llama_chat_format", formatter_module)


class OfflineLocalModel:
    def __init__(self, *, expected_facts):
        self.chat_handler = None
        self.chat_format = "fake"
        self._chat_handlers = {}
        self.metadata = {"tokenizer.chat_template": "{{ bos_token }}{% for message in messages %}{{ '[INST]' + message['content'] + '[/INST]' }}{% endfor %}"}
        self._model = SimpleNamespace(token_get_text={1: "<s>", 2: "</s>"}.__getitem__)
        self.expected_facts = expected_facts
        self.calls = []
        self.planner_observations = []
        self.reset_count = 0

    def token_eos(self):
        return 2

    def token_bos(self):
        return 1

    def tokenize(self, value, add_bos=True, special=False):
        del add_bos, special
        return re.findall(rb"\w+|[^\w\s]", value)

    def reset(self):
        self.reset_count += 1

    def create_chat_completion(self, *, messages, temperature, max_tokens, seed, response_format):
        del temperature, seed, response_format
        prompt = messages[0]["content"]
        self.calls.append({"prompt": prompt, "max_tokens": max_tokens})
        if "No final prose." in prompt:
            observation = json.loads(prompt.split("No final prose.\n", 1)[1])
            tables = observation["state"]["tables"]
            self.planner_observations.append(observation)
            if not tables:
                body = {"tool": "aggregate_kpi", "arguments": {"kpi_ids": ["KPI01"], "group_by": "country"}}
            elif "ranking" not in tables[-1]:
                body = {"tool": "rank_table", "arguments": {"table_ref": tables[-1]["view_ref"],
                    "kpi_id": "KPI01", "top_k": 3}}
            else:
                body = {"tool": "finish", "arguments": {"reason": "sufficient"}}
            raw = json.dumps(body)
        elif prompt.startswith(generation.INSTRUCTION + "\n"):
            payload = json.loads(prompt.rsplit("\n", 1)[-1])
            table = next((item for item in reversed(payload.get("tables", [])) if item.get("rows")), None)
            if not table:
                summary, claims = "No prepared table was available.", []
            else:
                row = table["rows"][0]
                group = row.get("group") or "All"
                amount = float(row.get("KPI01", 0))
                period = payload["scope"]["analysis_period"]
                summary = f"{group} generated GBP {amount:,.2f} during {period['start']} to {period['end']}."
                refs = [table["view_ref"]]
                claims = [{"text": summary, "supporting_refs": refs}]
            raw = json.dumps({"summary": summary, "claims": claims})
        elif prompt.startswith(auto_pilot.EXTRACTION_PROMPT):
            payload = json.loads(prompt.split("INPUT JSON: ", 1)[1])
            summary = payload["summary"]
            raw = json.dumps({"claims": [{"quote": summary, "start": 0, "end": len(summary),
                "kpi": "KPI01", "entity": None, "period": None, "filters": {}, "aggregation": "sum",
                "unit": "GBP", "number": None, "number_text": None, "numeric_kind": None,
                "rank": None, "direction": None, "citations": []}]})
        else:
            payload = json.loads(prompt.split("EVALUATION INPUT JSON:\n", 1)[1])
            summary = payload["summary"]
            extracted = payload.get("extracted_and_verified_claims", [])
            claim_ids = [item["claim_id"] for item in extracted]
            evidence = payload.get("trusted_evidence_inventory", [])
            ef = {item["fact_id"]: {"grade": 2 if claim_ids else 0, "status": "complete",
                "claim_ids": claim_ids[:1], "supporting_spans": [{"start": 0, "end": len(summary), "text": summary}] if claim_ids else [],
                "reason": "Offline provider plumbing fixture.", "evidence_refs": evidence[:1],
                "omission_confirmed": not bool(claim_ids), "unresolved_issues": []}
                for item in payload["expected_facts"]}
            assessments = [{"claim_id": cid, "factual_status": "factual", "classification": "U",
                "quantitative": False, "numerical_status": "unassessed", "scope_status": "IN",
                "citation_review_status": "assessed", "citation_checks": [], "status": "complete",
                "reason": "Offline provider plumbing fixture.", "unresolved_issues": []} for cid in claim_ids]
            qa = {item["qualification_id"]: {"correct": True, "reason": "Offline fixture.", "evidence_refs": []}
                  for item in payload.get("required_qualifications", [])}
            raw = json.dumps({"ef_assessments": ef, "recovered_claims": [], "claim_assessments": assessments,
                "qualification_assessments": qa, "question_relevance": 3, "clarity": 2,
                "segmentation_complete": True, "segmentation_unresolved_issues": [],
                "judgment_status": "complete", "unresolved_issues": []})
        return {"choices": [{"message": {"content": raw}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": len(self.tokenize(prompt.encode())), "completion_tokens": len(self.tokenize(raw.encode())),
                          "total_tokens": len(self.tokenize(prompt.encode())) + len(self.tokenize(raw.encode()))}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("GENERATION_PROVIDER", "local_gguf")
    monkeypatch.setenv("AUTO_EVALUATOR_PROVIDER", "local_gguf")
    monkeypatch.setenv("GENERATION_TEMPERATURE", "0")
    monkeypatch.setenv("GENERATION_MAX_OUTPUT_TOKENS", "700")
    monkeypatch.setenv("EVALUATOR_API_KEY", "offline-test-only")
    return TestClient(importlib.import_module("app.main").app)


def _snapshot_and_reference(client):
    csv = ("Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
           "1,A,Alpha,2,2011-03-01,2,1,UK\n2,B,Beta,3,2011-03-02,3,2,France\n"
           "3,C,Gamma,4,2011-03-03,4,3,EIRE\n4,D,Delta,1,2011-03-04,5,4,Netherlands\n")
    uploaded = client.post("/api/datasets/upload", files={"file": ("fixture.csv", csv, "text/csv")}).json()
    spec = {"scenario_id": "S04", "question_id": "Q004",
        "question": "Which three countries generated the highest Gross Positive Sales Value in March 2011?",
        "question_type": "ranking", "role_goal": "Identify leading countries by sales value.",
        "scope": {"analysis_period": {"start": "2011-03-01", "end": "2011-03-31"},
            "permitted_groupings": ["none", "month", "country", "product"]},
        "preparation": {"kpi_ids": ["KPI01"], "group_by": "country"}}
    response = client.post("/api/analytics", json={"dataset_id": uploaded["dataset_id"], "generation_scenario": spec})
    assert response.status_code == 200, response.text
    snapshot = response.json()["analytical_snapshot"]
    view_ref = snapshot["queryable_views"][0]["view_ref"]
    reference = {"protocol_version": "P04-graded-v2", "reference_version": "local-provider-offline-fixture-v1",
        "scenario_id": "S04", "snapshot_id": snapshot["identity"]["snapshot_id"],
        "dataset_hash": snapshot["identity"]["dataset_hash"], "question_id": "Q004",
        "citation_policy": "none", "expected_facts": [{"fact_id": "EF_LOCAL_FIXTURE",
            "statement": "Fixture: a highest-gross-sales country is reported.", "weight": 1,
            "weight_reason": "Offline provider adapter contract test only.",
            "anchors": {"0": "Absent", "1": "Limited", "2": "Mostly", "3": "Complete"},
            "evidence_refs": [view_ref]}], "required_qualifications": [],
        "reference_status": "PENDING", "split": "DEV", "provenance": {"kind": "test_fixture"}}
    auth = {"X-Evaluator-Key": "offline-test-only"}
    pending = client.put(f"/api/evaluations/graded/references/{snapshot['identity']['snapshot_id']}",
                         headers=auth, json=reference)
    assert pending.status_code == 200, pending.text
    reference["reference_status"] = "FROZEN"
    frozen = client.put(f"/api/evaluations/graded/references/{snapshot['identity']['snapshot_id']}",
                        headers=auth, json=reference)
    assert frozen.status_code == 200, frozen.text
    return snapshot, auth


def test_local_provider_runs_b1_b2_b3_auto_and_workspace_bundle_import(client, tmp_path, monkeypatch):
    from app.providers.registry import get_provider
    from app.providers import local_gguf
    from app.v2.auto_evaluation import evaluate_saved_run
    from app.v2.api import p04_workspace_export_bundle

    fake_model = OfflineLocalModel(expected_facts=1)
    fake_runtime = {"llm": fake_model, "llama_cpp": SimpleNamespace(), "runtime_version": "0.3.36",
        "runtime_system_info": "offline mocked CUDA test", "context": 8192, "seed": 0,
        "model_sha256": local_gguf.MODEL_SHA256, "model_id": local_gguf.MODEL_ID,
        "revision": local_gguf.MODEL_REVISION, "load_seconds": 0.1,
        "gpu_memory_before_mib": 0, "gpu_memory_after_mib": 9000, "gpu_layers_log": ["offloaded 10/10 layers to GPU"],
        "log_lines": [], "load_log_path": ""}
    monkeypatch.setattr(local_gguf, "_load_runtime", lambda: fake_runtime)
    snapshot, auth = _snapshot_and_reference(client)
    run_ids = {}
    for method in ("B1", "B2", "B3"):
        response = client.post("/api/summaries/generate", json={"snapshot_id": snapshot["identity"]["snapshot_id"], "method": method})
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["provider"] == "local_gguf" and run["model"] == local_gguf.MODEL_ID
        assert run["generation_config"]["model_sha256"] == local_gguf.MODEL_SHA256
        assert run["final_request_trace"]["request_timing"]["input_tokens"] > 0
        assert run["final_request_trace"]["logical_calls"] == 1
        assert run["final_request_trace"]["http_attempts"] == 0
        assert run["claim_validation"]["evidence_support_assessed"] is False
        run_ids[method] = run["run_id"]
    b3 = get_json("runs_v2", run_ids["B3"])
    assert [item["action"]["tool"] for item in b3["operation_history"]] == ["aggregate_kpi", "rank_table", "finish"]
    assert all(item["request_trace"]["logical_calls"] == 1 and item["request_trace"]["http_attempts"] == 0
               for item in b3["operation_history"])
    assert fake_model.planner_observations[0]["state"]["tables"] == []
    assert fake_model.planner_observations[1]["state"]["tables"]
    assert "rows" in fake_model.planner_observations[1]["state"]["tables"][0]

    evaluator = get_provider("local_gguf")
    report = evaluate_saved_run(run_ids["B1"], provider=evaluator, execution_context="DEV")
    assert report["execution_status"] == "completed"
    assert report["evaluator_log"]["provider"] == "local_gguf"
    assert report["auto_judgment_log"]["provider"] == "local_gguf"
    assert report["raw_judgment_response"] and report["score"]
    assert report["evaluator_log"]["provider_config"]["max_output_tokens"] == 2400
    assert report["auto_judgment_log"]["provider_config"]["max_output_tokens"] == 2400
    assert report["evaluator_log"]["request_trace"]["request_audit"]["provider"] == "local_gguf"
    assert report["auto_judgment_log"]["request_trace"]["request_audit"]["provider"] == "local_gguf"
    from app.v2.local_experiment import reusable_auto_record
    actual_auto_checkpoint = {"status": "completed", "identity_hash": "fixture-identity",
                              "evaluation_id": report["evaluation_id"]}
    actual_auto_expected = {"identity_hash": "fixture-identity", "run_id": run_ids["B1"],
        "reference_hash": report.get("reference_identity", {}).get("reference_hash"),
        "model": local_gguf.MODEL_ID, "model_sha256": local_gguf.MODEL_SHA256,
        "auto_report_version": report.get("auto_evaluation_version"),
        "evaluator_versions": report.get("evaluator_versions"),
        "scorer_version": report.get("score", {}).get("scorer_version"),
        "provider_config": {"max_output_tokens": 2400, "temperature": 0.0}}
    assert reusable_auto_record(actual_auto_checkpoint, report, actual_auto_expected)
    assert any(call["max_tokens"] == 700 for call in fake_model.calls)
    assert any(call["max_tokens"] == 512 for call in fake_model.calls)

    bundle = p04_workspace_export_bundle(run_ids["B1"], "colab-independent-review")
    assert bundle["bundle_type"] == "p04-review-handoff" and bundle["bundle_version"] == 2
    assert bundle["case"]["human_annotations"] == [] and bundle["case"]["drafts"] == []
    assert bundle["case"]["auto_reports"] == []  # Workspace keeps Auto hidden until independent Human submission.
    bundle_set = {"bundle_type": "p04-review-handoff-set", "bundle_version": 1,
        "contract_version": bundle["contract_version"],
        "manifest": {"case_count": 1, "dataset_included": False, "offline_review_ready": True}, "cases": [bundle]}
    import_root = tmp_path / "workspace-import"
    monkeypatch.setenv("DATA_DIR", str(import_root))
    imported = client.post("/api/evaluations/graded/workspace/bundles/import", headers=auth, json=bundle_set)
    assert imported.status_code == 200, imported.text
    assert imported.json()["offline_review_ready"] is True
    assert get_json("runs_v2", run_ids["B1"])["provider"] == "local_gguf"
    assert list_json("graded_annotations_v2") == []


def test_local_provider_rejects_context_overflow_before_model_call(monkeypatch):
    from app.providers import local_gguf
    fake_model = OfflineLocalModel(expected_facts=0)
    runtime = {"llm": fake_model, "context": 8192, "seed": 0, "runtime_version": "0.3.36",
        "runtime_system_info": "test", "load_seconds": 0, "gpu_memory_before_mib": 0,
        "gpu_memory_after_mib": 9000, "gpu_layers_log": ["offloaded 10/10 layers to GPU"],
        "model_sha256": local_gguf.MODEL_SHA256, "model_id": local_gguf.MODEL_ID,
        "revision": local_gguf.MODEL_REVISION}
    monkeypatch.setattr(local_gguf, "_load_runtime", lambda: runtime)
    provider = local_gguf.LocalGGUFProvider()
    with pytest.raises(HTTPException) as exc:
        provider.generate("token " * 9000, {})
    assert exc.value.detail["code"] == "LOCAL_CONTEXT_LIMIT_EXCEEDED"
    assert exc.value.detail["request_timing"]["context_check"] == "rejected_before_inference"
    assert fake_model.calls == []


def test_local_provider_failure_never_falls_back_to_paid_provider(monkeypatch):
    from app.providers import local_gguf
    from app.providers.registry import get_provider

    monkeypatch.setenv("GENERATION_PROVIDER", "local_gguf")
    monkeypatch.setenv("MISTRAL_API_KEY", "offline-test-only")
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-only")
    monkeypatch.setattr(local_gguf, "_load_runtime", lambda: (_ for _ in ()).throw(RuntimeError("CUDA unavailable")))
    provider = get_provider()
    assert isinstance(provider, local_gguf.LocalGGUFProvider)
    with pytest.raises(HTTPException) as exc:
        provider.generate("offline only", {})
    assert exc.value.detail["code"] == "LOCAL_GGUF_RUNTIME_LOAD_FAILED"
    assert exc.value.detail["failed_stage"] == "runtime_load"
    assert exc.value.detail["error_message"] == "CUDA unavailable"


def test_runtime_load_is_singleton_and_captures_cpp_offload_logs(tmp_path, monkeypatch):
    import sys
    from app.providers import local_gguf

    model_path = tmp_path / local_gguf.MODEL_FILENAME
    model_path.write_bytes(b"fixture only")
    callback_holder = {}
    class FakeLoadedModel:
        def __init__(self, **kwargs):
            assert kwargs["n_ctx"] == 8192 and kwargs["n_gpu_layers"] == -1
            callback_holder["callback"](1, b"offloaded 42/42 layers to GPU\n", None)
            self.chat_format = "fake"
            self._chat_handlers = {}

    backend = SimpleNamespace(llama_log_callback=real_callback_type(),
        llama_log_set=lambda callback, _user: callback_holder.update(callback=callback),
        )
    fake_module = SimpleNamespace(llama_cpp=backend, Llama=FakeLoadedModel, llama_supports_gpu_offload=lambda: True,
                                  llama_print_system_info=lambda: b"CUDA13")
    monkeypatch.setitem(sys.modules, "llama_cpp", fake_module)
    monkeypatch.setenv("LOCAL_GGUF_MODEL_PATH", str(model_path))
    monkeypatch.setenv("LOCAL_GGUF_REVISION", local_gguf.MODEL_REVISION)
    monkeypatch.setenv("LOCAL_GGUF_SHA256", local_gguf.MODEL_SHA256)
    monkeypatch.setenv("LOCAL_GGUF_LOAD_LOG_PATH", str(tmp_path / "llama-load.log"))
    monkeypatch.setattr(local_gguf, "_sha256", lambda _path: local_gguf.MODEL_SHA256)
    monkeypatch.setattr(local_gguf.importlib.metadata, "version", lambda _name: local_gguf.RUNTIME_VERSION)
    memory = iter((100, 1500))
    monkeypatch.setattr(local_gguf, "_gpu_memory_mib", lambda: next(memory))
    monkeypatch.setattr(local_gguf, "_runtime", None)
    monkeypatch.setattr(local_gguf, "_runtime_signature", None)
    one = local_gguf._load_runtime()
    two = local_gguf._load_runtime()
    assert one is two
    assert "offloaded 42/42 layers to GPU" in (tmp_path / "llama-load.log").read_text()


def test_local_resume_requires_complete_exact_identity_and_configuration():
    from app.v2.local_experiment import reusable_generation_record, reusable_auto_record

    expected = {"identity_hash": "identity-a", "snapshot_id": "snap_a", "snapshot_hash": "hash-a",
        "method": "B1", "provider": "local_gguf", "model": "ministral-local", "prompt_version": "writer-v2",
        "answer_contract_version": "contract-v2", "planner_prompt_version": None,
        "generation_config": {"model_sha256": "sha-a", "context_size": 8192, "max_output_tokens": 700}}
    run = {"run_id": "run_a", "status": "completed", "snapshot_id": "snap_a", "source_snapshot_hash": "hash-a",
        "method": "B1", "provider": "local_gguf", "model": "ministral-local", "prompt_version": "writer-v2",
        "method_manifest": {"answer_contract_version": "contract-v2"},
        "generation_config": {"model_sha256": "sha-a", "context_size": 8192, "max_output_tokens": 700}}
    checkpoint = {"run_id": "run_a", "status": "completed", "identity_hash": "identity-a"}
    assert reusable_generation_record(checkpoint, run, expected)
    assert not reusable_generation_record({**checkpoint, "identity_hash": "identity-b"}, run, expected)
    assert not reusable_generation_record(checkpoint, {**run, "status": "partial"}, expected)
    assert not reusable_generation_record(checkpoint, {**run, "generation_config": {**run["generation_config"], "context_size": 4096}}, expected)

    auto_expected = {"identity_hash": "identity-a", "run_id": "run_a", "reference_hash": "ref-a",
                     "model": "ministral-local", "model_sha256": "sha-a"}
    report = {"evaluation_id": "auto_a", "execution_status": "completed", "run_id": "run_a",
        "reference_identity": {"reference_hash": "ref-a"},
        "evaluator_versions": {"judgment_prompt": "prompt-v1"}, "score": {"scorer_version": "scorer-v1"},
        "evaluator_log": {"provider": "local_gguf", "model": "ministral-local", "provider_config": {"model_sha256": "sha-a", "max_output_tokens": 2400}},
        "auto_judgment_log": {"provider": "local_gguf", "model": "ministral-local", "provider_config": {"model_sha256": "sha-a", "max_output_tokens": 2400}}}
    auto_checkpoint = {"evaluation_id": "auto_a", "status": "completed", "identity_hash": "identity-a"}
    auto_expected.update(evaluator_versions={"judgment_prompt": "prompt-v1"}, scorer_version="scorer-v1",
                         provider_config={"max_output_tokens": 2400})
    auto_expected.update(auto_report_version="report-v1")
    report["auto_evaluation_version"] = "report-v1"
    assert reusable_auto_record(auto_checkpoint, report, auto_expected)
    assert not reusable_auto_record({**auto_checkpoint, "identity_hash": "identity-b"}, report, auto_expected)
    assert not reusable_auto_record(auto_checkpoint, {**report, "execution_status": "incomplete"}, auto_expected)
