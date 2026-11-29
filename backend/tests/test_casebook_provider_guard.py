"""The UI's catalogue version must not bypass the zero-hosted-API policy."""
import importlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.v2 import analytics, auto_evaluation, auto_pilot, generation
from app.v2.schemas import GenerationConfig


CASE_IDS = [f"D{i:02}" for i in range(1, 11)] + [f"H{i:02}" for i in range(1, 7)]
HOSTED = ("provider_a", "provider_b", "openai")


@pytest.mark.parametrize("case_id", CASE_IDS)
@pytest.mark.parametrize("provider_name", HOSTED)
def test_all_new_case_ids_reject_hosted_providers_with_current_ui_version(case_id, provider_name):
    snapshot = {"identity": {"scenario_id": case_id},
                "provenance": {"catalogue": {"version": "scenario-catalogue-v4-casebook16"}}}
    with pytest.raises(HTTPException) as failure:
        analytics.enforce_casebook_local_provider(snapshot, SimpleNamespace(name=provider_name))
    assert failure.value.status_code == 409
    assert failure.value.detail["code"] == "CASEBOOK16_LOCAL_PROVIDER_REQUIRED"


@pytest.mark.parametrize("provider_name", ("local_gguf", "mock"))
def test_casebook_allows_only_explicit_local_or_mock(provider_name):
    analytics.enforce_casebook_local_provider({"identity": {"scenario_id": "D01"}}, SimpleNamespace(name=provider_name))


def test_historical_s04_provider_policy_is_not_changed():
    analytics.enforce_casebook_local_provider({"identity": {"scenario_id": "S04"},
        "provenance": {"catalogue": {"version": "scenario-catalogue-v4-casebook16"}}}, SimpleNamespace(name="provider_a"))


@pytest.fixture
def ui_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("GENERATION_PROVIDER", "mock")
    monkeypatch.setenv("AUTO_EVALUATOR_PROVIDER", "mock")
    client = TestClient(importlib.import_module("app.main").app)
    upload = client.post("/api/datasets/upload", files={"file": ("tiny.csv",
        "Invoice,StockCode,Description,Quantity,InvoiceDate,Price,Customer ID,Country\n"
        "1,A,Alpha,2,2011-03-01,2,1,UK\n", "text/csv")})
    assert upload.status_code == 200, upload.text
    catalogue = client.get("/api/scenarios").json()
    prepared = client.post("/api/experiments/prepare", json={
        "dataset_id": upload.json()["dataset_id"], "scenario_id": "D01",
        "catalogue_hash": catalogue["catalogue_hash"], "evaluation_mode": False})
    assert prepared.status_code == 200, prepared.text
    snapshot = prepared.json()["analytical_snapshot"]
    assert snapshot["provenance"]["catalogue"]["version"] == "scenario-catalogue-v4-casebook16"
    return snapshot


def forbidden_provider(name):
    dispatch = Mock(side_effect=AssertionError("A hosted model must not be dispatched"))
    return SimpleNamespace(name=name, generate=dispatch, generate_evaluator=dispatch, generate_planner=dispatch)


@pytest.mark.parametrize("method", ("B1", "B2", "B3"))
@pytest.mark.parametrize("provider_name", HOSTED)
def test_ui_prepared_cases_block_hosted_generation_before_any_dispatch(ui_snapshot, monkeypatch, method, provider_name):
    provider = forbidden_provider(provider_name)
    monkeypatch.setattr(generation, "get_provider", lambda: provider)
    with pytest.raises(HTTPException) as failure:
        generation.generate(ui_snapshot, method, GenerationConfig())
    assert failure.value.detail["code"] == "CASEBOOK16_LOCAL_PROVIDER_REQUIRED"
    provider.generate.assert_not_called()


@pytest.mark.parametrize("provider_name", HOSTED)
def test_ui_prepared_case_blocks_both_auto_entry_points(ui_snapshot, monkeypatch, provider_name):
    provider = forbidden_provider(provider_name)
    run = {"run_id": "run_0000000000000001", "snapshot_id": ui_snapshot["identity"]["snapshot_id"]}
    monkeypatch.setattr(auto_pilot, "get_json", lambda category, _: run if category == "runs_v2" else ui_snapshot)
    with pytest.raises(HTTPException) as pilot_failure:
        auto_pilot.evaluate_run(run["run_id"], provider=provider)
    assert pilot_failure.value.detail["code"] == "CASEBOOK16_LOCAL_PROVIDER_REQUIRED"
    monkeypatch.setattr(auto_evaluation, "get_json", lambda *_: run)
    monkeypatch.setattr(auto_evaluation, "load_snapshot", lambda _: ui_snapshot)
    monkeypatch.setattr(auto_evaluation, "_identity", lambda *_: {})
    monkeypatch.setattr(auto_evaluation, "_reference", lambda *_: {})
    with pytest.raises(HTTPException) as auto_failure:
        auto_evaluation.evaluate_saved_run(run["run_id"], provider=provider)
    assert auto_failure.value.detail["code"] == "CASEBOOK16_LOCAL_PROVIDER_REQUIRED"
    provider.generate.assert_not_called()
