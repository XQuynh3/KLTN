import importlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.schemas import AnalyticalSnapshot

DEMO = Path(__file__).parents[1] / "sample_data" / "retail_demo.csv"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "storage"))
    monkeypatch.setenv("GENERATION_MODE", "mock")
    monkeypatch.setenv("GENERATION_PROVIDER", "mock")
    monkeypatch.setenv("SPARSE_ROW_THRESHOLD", "5")
    monkeypatch.setenv("SPARSE_INVOICE_THRESHOLD", "3")
    monkeypatch.setenv("CONSISTENT_MIN_KPIS", "3")
    monkeypatch.setenv("EVALUATOR_API_KEY", "legacy-test-key")
    yield TestClient(importlib.import_module("app.main").app, headers={"X-Evaluator-Key": "legacy-test-key"})


def upload(client):
    with DEMO.open("rb") as f:
        res = client.post(
            "/api/datasets/upload",
            files={"file": ("retail_demo.csv", f, "text/csv")},
        )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ready"
    assert body["preprocessing"]["canonical_columns"] == [
        "invoice_no", "stock_code", "description", "quantity",
        "invoice_date", "unit_price", "customer_id", "country",
    ]
    assert body["metadata"]["dataset_start"] == "2009-11-03"
    assert body["metadata"]["dataset_end"] == "2009-12-20"
    return body["dataset_id"]


def create_snapshot(client, dataset_id, *, filters=None, scenario=True):
    body = {
        "dataset_id": dataset_id,
        "scope": {
            "analysis_period": {"start": "2009-12-01", "end": "2009-12-31"},
            "comparison_enabled": True,
            "comparison_period": {"start": "2009-11-01", "end": "2009-11-30"},
            "filters": filters or {"country": None, "product": None},
        },
        "scenario": (
            {"scenario_id": "S02", "target_refs": ["KPI01", "CMP01"]}
            if scenario else None
        ),
    }
    res = client.post("/api/v1/analytics", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def test_health_and_swagger_contract(client):
    assert client.get("/health").json() == {"status": "ok"}
    routes = client.get("/openapi.json").json()["paths"]
    required = [
        ("/api/datasets/upload", "post"),
        ("/api/v1/analytics", "post"),
        ("/api/v1/snapshots/{snapshot_id}", "get"),
        ("/api/v1/summaries/generate", "post"),
        ("/api/v1/summaries/runs/{run_id}", "get"),
        ("/api/v1/benchmarks/run", "post"),
        ("/api/v1/benchmarks/{benchmark_run_id}", "get"),
        ("/api/v1/evaluations/annotations", "post"),
        ("/api/v1/evaluations/{benchmark_run_id}", "get"),
    ]
    for endpoint, verb in required:
        assert endpoint in routes and verb in routes[endpoint]


def test_page1_validation_and_metadata(client):
    upload(client)

    bad_ext = client.post(
        "/api/datasets/upload",
        files={"file": ("data.txt", b"x", "text/plain")},
    )
    assert bad_ext.status_code == 415
    assert bad_ext.json()["detail"]["error"]["code"] == "INVALID_FILE_FORMAT"

    missing_csv = b"Quantity,InvoiceDate\n2,2009-12-03\n"
    missing = client.post(
        "/api/datasets/upload",
        files={"file": ("bad.csv", missing_csv, "text/csv")},
    )
    assert missing.status_code == 422
    assert missing.json()["detail"]["error"]["code"] == "MISSING_REQUIRED_COLUMNS"


def test_kpis_comparisons_and_canonical_snapshot(client):
    dataset_id = upload(client)
    response = create_snapshot(client, dataset_id)
    snapshot = response["analytical_snapshot"]

    # Canonical Pydantic schema validates the persisted API payload.
    AnalyticalSnapshot.model_validate(snapshot)

    values = {p["id"]: p["value"] for p in snapshot["analytical_results"]["kpis"]}
    assert values == {
        "KPI01": 100.0,
        "KPI02": 10.0,
        "KPI03": 85.0,
        "KPI04": 12,
        "KPI05": 4,
        "KPI06": 3,
    }

    cmp01 = snapshot["analytical_results"]["comparisons"][0]
    assert cmp01["comparison_value"] == 25.0
    assert cmp01["percentage_change"] == pytest.approx(300.0)
    assert cmp01["direction"] == "increase"

    assert snapshot["interpretation"]["context"]["user_provided"] is None
    for condition in snapshot["interpretation"]["reporting_conditions"]:
        assert "applies_to" in condition
        assert "supporting_refs" not in condition
        assert condition["severity"] == "warning"
    for item in snapshot["evaluation_reference"]["forbidden_claim_types"]:
        assert set(item) == {"type", "description"}

    loaded = client.get(f'/api/v1/snapshots/{response["snapshot_id"]}')
    assert loaded.status_code == 200
    assert loaded.json() == snapshot


def test_reporting_condition_details_and_context_templates(client):
    dataset_id = upload(client)
    snapshot = create_snapshot(client, dataset_id)["analytical_snapshot"]
    conditions = {c["type"]: c for c in snapshot["interpretation"]["reporting_conditions"]}

    missing = conditions["missing_customer_id"]
    assert missing["details"]["eligible_rows"] == 5
    assert missing["details"]["missing_customer_rows"] == 1
    assert missing["details"]["missing_rate"] == pytest.approx(0.2)
    assert missing["details"]["coverage_rate"] == pytest.approx(0.8)

    adjustment = conditions["non_c_negative_adjustment"]
    assert adjustment["details"]["row_count"] == 1
    assert adjustment["details"]["adjustment_value"] == pytest.approx(5.0)

    assert "partial_period" in conditions
    assert "unequal_period_coverage" in conditions
    unequal = conditions["unequal_period_coverage"]
    # Effective calendar coverage clipped to dataset boundaries: Dec 1-20 vs Nov 3-30.
    assert unequal["details"]["current_days"] == 20
    assert unequal["details"]["comparison_days"] == 28

    contexts = {c["source_condition_ref"]: c["text"] for c in snapshot["interpretation"]["context"]["derived"]}
    assert "20.0%" in contexts[missing["condition_id"]]
    assert "1 negative-quantity records" in contexts[adjustment["condition_id"]]


def test_zero_baseline_generates_qualification(client):
    dataset_id = upload(client)
    body = {
        "dataset_id": dataset_id,
        "scope": {
            "analysis_period": {"start": "2009-12-01", "end": "2009-12-31"},
            "comparison_enabled": True,
            "comparison_period": {"start": "2009-10-01", "end": "2009-10-31"},
            "filters": {"country": None, "product": None},
        },
        "scenario": None,
    }
    res = client.post("/api/v1/analytics", json=body)
    assert res.status_code == 200, res.text
    snap = res.json()["analytical_snapshot"]
    comps = snap["analytical_results"]["comparisons"]
    assert all(c["percentage_change"] is None and not c["percentage_defined"] for c in comps)
    zero_conditions = [c for c in snap["interpretation"]["reporting_conditions"] if c["type"] == "zero_baseline"]
    assert len(zero_conditions) == 6
    zero_refs = {c["condition_id"] for c in zero_conditions}
    qualifications = snap["evaluation_reference"]["required_qualifications"]
    assert zero_refs.issubset({q["trigger_condition_ref"] for q in qualifications})


def test_filtered_scope_adds_scope_generalization(client):
    dataset_id = upload(client)
    snap = create_snapshot(
        client,
        dataset_id,
        filters={"country": "United Kingdom", "product": None},
    )["analytical_snapshot"]
    forbidden = {x["type"] for x in snap["evaluation_reference"]["forbidden_claim_types"]}
    assert "scope_generalization" in forbidden


def test_page3_b1_b2_b3_m1_isolation_and_run_get(client):
    dataset_id = upload(client)
    sid = create_snapshot(client, dataset_id)["snapshot_id"]

    expected_keys = {
        "B1": {"scope", "kpis", "comparisons"},
        "B2": {"scope", "kpis", "comparisons", "derived_patterns", "evidence"},
        "B3": {"scope", "kpis", "comparisons", "reporting_conditions", "derived_context"},
        "M1": {"scope", "kpis", "comparisons", "derived_patterns", "evidence", "reporting_conditions", "derived_context"},
    }

    for method in ("B1", "B2", "B3", "M1"):
        res = client.post(
            "/api/v1/summaries/generate",
            json={
                "snapshot_id": sid,
                "method": method,
                "summary_scope": {"type": "entire_analysis", "kpi_id": None},
                "user_context": None,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["method"] == method
        assert body["provider"] == "mock"
        assert "claims" in body

        run = client.get(f'/api/v1/summaries/runs/{body["run_id"]}')
        assert run.status_code == 200, run.text
        record = run.json()
        assert set(record["generation_input"]) == expected_keys[method]
        assert "evaluation_reference" not in record["generation_input"]
        assert "evaluation_reference" not in record["prompt"]
        assert record["generation_config"]["temperature"] == 0
        assert record["generation_config"]["max_output_tokens"] == 700


def test_single_kpi_scope_and_user_context_storage(client):
    dataset_id = upload(client)
    sid = create_snapshot(client, dataset_id)["snapshot_id"]
    res = client.post(
        "/api/v1/summaries/generate",
        json={
            "snapshot_id": sid,
            "method": "B2",
            "summary_scope": {"type": "single_kpi", "kpi_id": "KPI01"},
            "user_context": "A promotion may have occurred.",
        },
    )
    assert res.status_code == 200, res.text
    from app.storage import get_json
    run = get_json("runs", res.json()["run_id"])
    assert [k["id"] for k in run["generation_input"]["kpis"]] == ["KPI01"]
    assert all(c["kpi_id"] == "KPI01" for c in run["generation_input"]["comparisons"])
    assert run["user_context"]["verified"] is False
    assert "user_context" not in run["generation_input"]
    fetched = client.get(f'/api/v1/summaries/runs/{res.json()["run_id"]}')
    assert fetched.status_code == 200
    assert fetched.json()["user_context"]["verified"] is False


def test_page4_benchmark_annotation_and_evaluation_workspace(client):
    dataset_id = upload(client)
    sid = create_snapshot(client, dataset_id)["snapshot_id"]
    bench = client.post("/api/v1/benchmarks/run", json={"snapshot_id": sid})
    assert bench.status_code == 200, bench.text
    record = bench.json()
    assert [r["method"] for r in record["runs"]] == ["B1", "B2", "B3", "M1"]
    assert len({r["model"] for r in record["runs"]}) == 1

    fetched = client.get(f'/api/v1/benchmarks/{record["benchmark_run_id"]}')
    assert fetched.status_code == 200
    assert fetched.json() == record

    ann = client.post(
        "/api/v1/evaluations/annotations",
        json={
            "benchmark_run_id": record["benchmark_run_id"],
            "method": "B1",
            "annotations": [
                {"target_type": "expected_fact", "target_id": "EF01", "label": "present_correct"},
                {"target_type": "required_qualification", "target_id": "Q01", "label": "missing"},
                {"target_type": "claim", "target_id": "CLM01", "label": "supported"},
                {"target_type": "traceability", "target_id": "CLM01", "label": "supports"},
            ],
        },
    )
    assert ann.status_code == 200, ann.text

    workspace = client.get(f'/api/v1/evaluations/{record["benchmark_run_id"]}')
    assert workspace.status_code == 200, workspace.text
    w = workspace.json()
    assert w["metrics"]["status"] == "pending_formula_freeze"
    assert w["evaluation_reference"]["expected_facts"]
    assert len(w["annotations"]) == 1


def test_invalid_snapshot_and_invalid_target_refs(client):
    assert client.get("/api/v1/snapshots/snap_ffffffffffffffff").status_code == 404
    dataset_id = upload(client)
    body = {
        "dataset_id": dataset_id,
        "scope": {
            "analysis_period": {"start": "2009-12-01", "end": "2009-12-31"},
            "comparison_enabled": False,
            "comparison_period": None,
            "filters": {"country": None, "product": None},
        },
        "scenario": {"scenario_id": "TEST", "target_refs": ["CMP99"]},
    }
    res = client.post("/api/v1/analytics", json=body)
    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "INVALID_TARGET_REFS"
