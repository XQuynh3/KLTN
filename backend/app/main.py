"""Unified FastAPI backend for Page 1–4."""
from __future__ import annotations

import os
from pathlib import Path
from dotenv import dotenv_values, load_dotenv

# Local secrets stay in backend/.env; deployment environment takes precedence.
ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def load_backend_environment(env_file: Path = ENV_FILE) -> None:
    load_dotenv(env_file, override=False)
    # python-dotenv leaves an already-defined but empty process variable untouched.
    # Use the local secret only when the deployment/process environment has no value.
    for key_name in ("GROQ_API_KEY", "EVALUATOR_API_KEY"):
        if not os.getenv(key_name, "").strip():
            local_key = dotenv_values(env_file).get(key_name)
            if isinstance(local_key, str) and local_key.strip():
                os.environ[key_name] = local_key.strip()


load_backend_environment()

import hashlib
import io
from datetime import datetime, timezone

import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from .analytics import make_snapshot
from .generation import generate
from .schemas import (
    AnalyticsRequest,
    AnalyticsResponse,
    AnalyticalSnapshot,
    AnnotationRequest,
    BenchmarkRequest,
    SummaryRequest,
    SummaryResponse,
    SummaryRun,
    SummaryScope,
)
from .storage import base_dir, get_dataset, get_json, list_json, new_id, put_json, save_dataset

app = FastAPI(
    title="Retail Summary Reliability API",
    version="3.0.0",
    description=(
        "Unified Page 1–4 FastAPI backend. Analytical values are deterministic. "
        "GENERATION_MODE=mock is for plumbing tests only, not thesis experiment output."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ALIASES = {
    "InvoiceNo": "invoice_no",
    "Invoice": "invoice_no",
    "invoice_no": "invoice_no",
    "StockCode": "stock_code",
    "stock_code": "stock_code",
    "Description": "description",
    "description": "description",
    "Quantity": "quantity",
    "quantity": "quantity",
    "InvoiceDate": "invoice_date",
    "invoice_date": "invoice_date",
    "UnitPrice": "unit_price",
    "Price": "unit_price",
    "unit_price": "unit_price",
    "CustomerID": "customer_id",
    "Customer ID": "customer_id",
    "customer_id": "customer_id",
    "Country": "country",
    "country": "country",
}
CANONICAL_COLUMNS = [
    "invoice_no",
    "stock_code",
    "description",
    "quantity",
    "invoice_date",
    "unit_price",
    "customer_id",
    "country",
]
REQUIRED = set(CANONICAL_COLUMNS)


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok"}


def _dataset_record(meta: dict) -> dict | None:
    dataset_id = meta.get("dataset_id")
    if not isinstance(dataset_id, str):
        return None
    csv_path = base_dir() / "datasets" / f"{dataset_id}.csv"
    if not csv_path.is_file():
        return None
    return {
        "dataset_id": dataset_id,
        "file_name": meta.get("file_name"),
        "status": meta.get("status"),
        "validation": meta.get("validation"),
        "preprocessing": meta.get("preprocessing"),
        "metadata": meta.get("metadata"),
        "byte_size": csv_path.stat().st_size,
    }


@app.get("/api/datasets", summary="Page 1: list datasets already stored on this backend", tags=["Page 1"])
def list_datasets():
    records = []
    for meta in list_json("dataset_meta"):
        record = _dataset_record(meta)
        if record is not None:
            records.append(record)
    records.sort(key=lambda item: item["dataset_id"])
    return {"datasets": records}


@app.get("/api/datasets/{dataset_id}", summary="Page 1: load one stored dataset metadata", tags=["Page 1"])
def get_stored_dataset(dataset_id: str):
    record = _dataset_record(get_json("dataset_meta", dataset_id))
    if record is None:
        raise HTTPException(
            404,
            detail={"error": {"code": "DATASET_FILE_MISSING", "message": "Dataset metadata exists but CSV is missing", "details": {"dataset_id": dataset_id}}},
        )
    return record


@app.post("/api/datasets/upload", summary="Page 1: upload CSV, validate & preprocess", tags=["Page 1"])
async def upload(file: UploadFile = File(description="CSV file (UCI Online Retail II schema)")):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            415,
            detail={"error": {"code": "INVALID_FILE_FORMAT", "message": "Expected a .csv file", "details": {}}},
        )
    raw = await file.read()
    if not raw or not raw.strip():
        raise HTTPException(
            422,
            detail={"error": {"code": "EMPTY_DATASET", "message": "CSV is empty", "details": {}}},
        )
    try:
        frame = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig", dtype="string", low_memory=False)
    except Exception as exc:
        raise HTTPException(
            422,
            detail={"error": {"code": "CSV_PARSE_ERROR", "message": str(exc), "details": {}}},
        ) from exc
    if frame.empty:
        raise HTTPException(
            422,
            detail={"error": {"code": "EMPTY_DATASET", "message": "CSV has no data rows", "details": {}}},
        )

    renaming = {name: ALIASES[name] for name in frame.columns if name in ALIASES}
    if len(set(renaming.values())) != len(renaming):
        raise HTTPException(
            422,
            detail={
                "error": {
                    "code": "TYPE_VALIDATION_ERROR",
                    "message": "Duplicate source aliases map to the same canonical column",
                    "details": {},
                }
            },
        )
    frame = frame.rename(columns=renaming)
    missing = sorted(REQUIRED.difference(frame.columns))
    if missing:
        raise HTTPException(
            422,
            detail={
                "error": {
                    "code": "MISSING_REQUIRED_COLUMNS",
                    "message": "Required columns are missing.",
                    "details": {"missing_columns": missing},
                }
            },
        )

    frame = frame[CANONICAL_COLUMNS].copy()
    frame = frame.replace(r"^\s*$", pd.NA, regex=True)
    missing_values = {k: int(v) for k, v in frame.isna().sum().items()}
    duplicates = int(frame.duplicated().sum())

    for col in ("invoice_no", "stock_code", "description", "customer_id", "country"):
        frame[col] = frame[col].astype("string")

    issues = []
    for col in ("quantity", "unit_price"):
        values = pd.to_numeric(frame[col], errors="coerce")
        bad = frame[col].notna() & (values.isna() | values.isin([float("inf"), float("-inf")]))
        if bad.any():
            issues.append({"column": col, "invalid_rows": int(bad.sum())})
        frame[col] = values.astype("float64")

    dates = pd.to_datetime(frame.invoice_date, errors="coerce", dayfirst=False)
    bad_dates = frame.invoice_date.notna() & dates.isna()
    if bad_dates.any():
        issues.append({"column": "invoice_date", "invalid_rows": int(bad_dates.sum())})
    if issues:
        raise HTTPException(
            422,
            detail={
                "error": {
                    "code": "TYPE_VALIDATION_ERROR",
                    "message": "Unparseable values in required numeric/date fields",
                    "details": {"type_issues": issues},
                }
            },
        )
    frame["invoice_date"] = dates

    non_int = frame.quantity.notna() & (frame.quantity % 1 != 0)
    if non_int.any():
        raise HTTPException(
            422,
            detail={
                "error": {
                    "code": "TYPE_VALIDATION_ERROR",
                    "message": "Quantity contains fractional values",
                    "details": {"invalid_rows": int(non_int.sum())},
                }
            },
        )
    frame["quantity"] = frame.quantity.astype("Int64")

    violations = {
        "non_positive_price_rows": int(frame.unit_price.le(0).sum()),
        "non_positive_quantity_rows": int(frame.quantity.le(0).sum()),
        "non_c_negative_quantity_rows": int(
            (frame.quantity.lt(0) & ~frame.invoice_no.fillna("").str.upper().str.startswith("C")).sum()
        ),
        "missing_date_rows": int(frame.invoice_date.isna().sum()),
    }

    ident = new_id("dataset")
    digest = hashlib.sha256(raw).hexdigest()
    dataset_start = str(frame.invoice_date.min().date()) if frame.invoice_date.notna().any() else None
    dataset_end = str(frame.invoice_date.max().date()) if frame.invoice_date.notna().any() else None
    meta = {
        "dataset_id": ident,
        "file_name": file.filename,
        "status": "ready",
        "sha256": digest,
        "validation": {
            "row_count": len(frame),
            "missing_values": missing_values,
            "duplicate_rows": duplicates,
            "type_issues": [],
            "rule_violations": violations,
        },
        "preprocessing": {
            "processed_row_count": len(frame),
            "canonical_columns": CANONICAL_COLUMNS,
            "transformations": [
                "source column aliases normalized",
                "blank strings normalized to null",
                "quantity/unit_price parsed to numeric",
                "invoice_date parsed to datetime",
                "abnormal and duplicate rows retained for rule-based downstream handling",
            ],
        },
        "metadata": {"dataset_start": dataset_start, "dataset_end": dataset_end},
    }
    try:
        save_dataset(ident, frame)
        put_json("dataset_meta", ident, meta)
    except Exception as exc:
        raise HTTPException(
            500,
            detail={
                "error": {
                    "code": "DATASET_SAVE_ERROR",
                    "message": "Failed to persist processed dataset",
                    "details": {"reason": str(exc)},
                }
            },
        ) from exc
    return {k: v for k, v in meta.items() if k != "sha256"}


@app.post(
    "/api/v1/analytics",
    response_model=AnalyticsResponse,
    summary="Page 2: compute analytics and freeze AnalyticalSnapshot",
    tags=["Page 2"],
)
def analytics(request: AnalyticsRequest):
    df = get_dataset(request.dataset_id)
    meta = get_json("dataset_meta", request.dataset_id)
    snap_id = new_id("snap")
    created_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    snapshot = make_snapshot(df, request, meta, snap_id, created_at)
    put_json("snapshots", snap_id, snapshot.model_dump(mode="json"))
    return {"snapshot_id": snap_id, "analytical_snapshot": snapshot}


@app.get(
    "/api/v1/snapshots/{snapshot_id}",
    response_model=AnalyticalSnapshot,
    summary="Page 2–4: reload frozen AnalyticalSnapshot",
    tags=["Page 2"],
)
def snapshot(snapshot_id: str):
    return AnalyticalSnapshot.model_validate(get_json("snapshots", snapshot_id))


@app.post(
    "/api/v1/summaries/generate",
    response_model=SummaryResponse,
    summary="Page 3: generate one B1/B2/B3/M1 summary",
    tags=["Page 3"],
)
def summary(request: SummaryRequest):
    snap = AnalyticalSnapshot.model_validate(get_json("snapshots", request.snapshot_id))
    run = generate(
        snap,
        request.method.value,
        request.summary_scope,
        user_context=request.user_context,
    )
    return {k: run[k] for k in ("run_id", "snapshot_id", "method", "summary", "claims", "provider", "model", "prompt_version")}


@app.get(
    "/api/v1/summaries/runs/{run_id}",
    response_model=SummaryRun,
    summary="Page 3: inspect a persisted generation run",
    tags=["Page 3"],
)
def summary_run(run_id: str):
    return SummaryRun.model_validate(get_json("runs", run_id))


@app.post("/api/v1/benchmarks/run", summary="Page 4: run B1/B2/B3/M1 on the same snapshot", tags=["Page 4"])
def benchmark(request: BenchmarkRequest):
    snap = AnalyticalSnapshot.model_validate(get_json("snapshots", request.snapshot_id))
    bench_id = new_id("bench")
    runs = []
    for method in ("B1", "B2", "B3", "M1"):
        run = generate(snap, method, SummaryScope(), user_context=None, benchmark_run_id=bench_id)
        runs.append(
            {
                "run_id": run["run_id"],
                "method": method,
                "summary": run["summary"],
                "claims": run["claims"],
                "provider": run["provider"],
                "model": run["model"],
                "prompt_version": run["prompt_version"],
            }
        )
    record = {
        "benchmark_run_id": bench_id,
        "snapshot_id": request.snapshot_id,
        "runs": runs,
        "generation_config": runs and get_json("runs", runs[0]["run_id"])["generation_config"],
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    put_json("benchmarks", bench_id, record)
    return record


@app.get("/api/v1/benchmarks/{benchmark_run_id}", summary="Page 4: retrieve persisted benchmark", tags=["Page 4"])
def get_benchmark(benchmark_run_id: str):
    return get_json("benchmarks", benchmark_run_id)


ALLOWED_LABELS = {
    "expected_fact": {"present_correct", "missing", "incorrect"},
    "required_qualification": {"present_correct", "missing", "incorrect_misleading"},
    "claim": {"supported", "incorrect", "unsupported", "not_verifiable"},
    "traceability": {"supports", "does_not_support", "cannot_determine"},
}


@app.post("/api/v1/evaluations/annotations", summary="Page 4: save human annotations", tags=["Page 4"])
def save_annotations(request: AnnotationRequest):
    bench = get_json("benchmarks", request.benchmark_run_id)
    snap = AnalyticalSnapshot.model_validate(get_json("snapshots", bench["snapshot_id"]))
    snap_dict = snap.model_dump(mode="json")
    expected_ids = {x["fact_id"] for x in snap_dict["evaluation_reference"]["expected_facts"]}
    qualification_ids = {x["qualification_id"] for x in snap_dict["evaluation_reference"]["required_qualifications"]}
    method_runs = {r["method"]: r["run_id"] for r in bench["runs"]}
    if request.method.value not in method_runs:
        raise HTTPException(422, detail={"code": "METHOD_NOT_IN_BENCHMARK", "method": request.method.value})
    claim_count = len(get_json("runs", method_runs[request.method.value])["claims"])

    for annotation in request.annotations:
        allowed = ALLOWED_LABELS[annotation.target_type]
        if annotation.label not in allowed:
            raise HTTPException(
                422,
                detail={"code": "INVALID_LABEL", "target_type": annotation.target_type, "allowed": sorted(allowed)},
            )
        if annotation.target_type == "expected_fact" and annotation.target_id not in expected_ids:
            raise HTTPException(422, detail=f"Unknown fact_id: {annotation.target_id}")
        if annotation.target_type == "required_qualification" and annotation.target_id not in qualification_ids:
            raise HTTPException(422, detail=f"Unknown qualification_id: {annotation.target_id}")
        if annotation.target_type in {"claim", "traceability"}:
            # Claim targets use CLM01..CLMnn for the selected method run.
            valid_claim_ids = {f"CLM{i:02d}" for i in range(1, claim_count + 1)}
            if annotation.target_id not in valid_claim_ids:
                raise HTTPException(422, detail=f"Unknown claim target: {annotation.target_id}")

    ident = new_id("annotation")
    record = {
        "annotation_id": ident,
        "benchmark_run_id": request.benchmark_run_id,
        "snapshot_id": bench["snapshot_id"],
        "method": request.method.value,
        "annotations": [a.model_dump() for a in request.annotations],
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    put_json("annotations", ident, record)
    return {"status": "saved", "annotation_id": ident, "count": len(request.annotations)}


@app.get("/api/v1/evaluations/{benchmark_run_id}", summary="Page 4: retrieve evaluation workspace", tags=["Page 4"])
def evaluation_workspace(benchmark_run_id: str):
    bench = get_json("benchmarks", benchmark_run_id)
    snap = AnalyticalSnapshot.model_validate(get_json("snapshots", bench["snapshot_id"]))

    # File storage has no index; enumerate annotation records belonging to this benchmark.
    from .storage import list_json

    annotations = [
        item for item in list_json("annotations")
        if item.get("benchmark_run_id") == benchmark_run_id
    ]
    return {
        "benchmark": bench,
        "evaluation_reference": snap.evaluation_reference.model_dump(mode="json"),
        "annotations": annotations,
        "metrics": {"status": "pending_formula_freeze", "results": None},
    }


# The v1 routes retain historical method semantics, and are operator-only because
# their snapshots contain embedded evaluator references. New FE clients use /api.
from .v2.api import router as v2_router, evaluator_access


@app.middleware("http")
async def protect_legacy_api(request, call_next):
    if request.url.path.startswith("/api/v1/"):
        try:
            evaluator_access(request.headers.get("x-evaluator-key"))
        except HTTPException as exc:
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return await call_next(request)


app.include_router(v2_router)
