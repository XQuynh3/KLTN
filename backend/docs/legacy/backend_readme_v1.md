# Retail Summary Reliability API — Unified Page 1–4 Backend

FastAPI + Pandas + Pydantic backend for the thesis **Evaluating the Reliability of LLM-Generated Summaries for Retail Sales Analytics**.

This package merges:

- corrected Page 1–2 deterministic analytics;
- canonical shared schemas/API contracts;
- Page 3 B1/B2/B3/M1 summary generation;
- Page 4 benchmark + human-annotation workspace.

## 1. Source of truth

Technical contracts live in `docs/technical/`.

Important precedence:

1. `canonical_schema_v1.md`
2. `analytical_rulebook_v1.md`
3. `api_contract_v1.md`
4. `generation_method_contract_v1.md`
5. `integration_contract_v1.md`
6. `acceptance_tests_v1.md`

Research/design references are in `docs/research/`:

- `experiment_plan_v1.1.md`
- `kpi_dictionary_v1.1.md`
- `scenario_catalogue_v1.1.md`

Do not silently rename shared fields or change deterministic rules without versioning the contract.

## 2. Setup

Python 3.10+; Python 3.11–3.13 recommended.

```powershell
cd retail_reliability_api
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m pytest -q
uvicorn app.main:app --reload
```

Swagger:

```text
http://127.0.0.1:8000/docs
```

## 3. API flow

```text
Page 1
POST /api/datasets/upload
  ↓ dataset_id

Page 2
POST /api/analytics
  ↓ snapshot_id + AnalyticalSnapshot
GET /api/snapshots/{snapshot_id}

Page 3
POST /api/summaries/generate
GET  /api/summaries/runs/{run_id}

Page 4
POST /api/benchmarks/run
GET  /api/benchmarks/{benchmark_run_id}
POST /api/evaluations/annotations
GET  /api/evaluations/{benchmark_run_id}
```

Health check:

```text
GET /health
```

## 4. Page 1 example

Upload `sample_data/retail_demo.csv` with:

```text
POST /api/datasets/upload
```

The backend:

- accepts UCI aliases such as `Invoice`/`InvoiceNo`, `Price`/`UnitPrice`, `Customer ID`/`CustomerID`;
- parses canonical columns;
- reports missing values, duplicates and rule-violation metadata;
- preserves abnormal/duplicate rows unless a frozen rule says otherwise;
- persists the processed dataset and returns `dataset_id`.

## 5. Page 2 example

```json
{
  "dataset_id": "dataset_REPLACE_ME",
  "scope": {
    "analysis_period": {"start": "2009-12-01", "end": "2009-12-31"},
    "comparison_enabled": true,
    "comparison_period": {"start": "2009-11-01", "end": "2009-11-30"},
    "filters": {"country": null, "product": null}
  },
  "scenario": {
    "scenario_id": "S02",
    "target_refs": ["KPI01", "CMP01"]
  }
}
```

The response contains a canonical `AnalyticalSnapshot` with:

- six KPIs;
- comparisons;
- five derived-pattern types;
- six reporting-condition types;
- deterministic derived context;
- evidence;
- evaluator-only `evaluation_reference`;
- provenance.

For `sample_data/retail_demo.csv`, December 2009 produces:

- KPI01 = 100 GBP
- KPI02 = 10 GBP
- KPI03 = 85 GBP
- KPI04 = 12 units
- KPI05 = 4 invoices
- KPI06 = 3 identifiable customers

## 6. Page 3 example

```json
{
  "snapshot_id": "snap_REPLACE_ME",
  "method": "B1",
  "summary_scope": {
    "type": "entire_analysis",
    "kpi_id": null
  },
  "user_context": null
}
```

Method projections are frozen as:

```text
B1 = scope + KPIs + comparisons
B2 = B1 + derived_patterns + evidence
B3 = B1 + reporting_conditions + derived_context
M1 = B1 + both treatment groups
```

`evaluation_reference` is never included in generation input/prompt.

`GET /api/summaries/runs/{run_id}` returns the persisted prompt, exact generation input, raw output, parsed summary, claims and model/config metadata for reproducibility.

## 7. Page 4 benchmark

```json
{
  "snapshot_id": "snap_REPLACE_ME"
}
```

`POST /api/benchmarks/run` generates B1/B2/B3/M1 from the **same frozen snapshot** and same model/configuration.

Retrieve later with:

```text
GET /api/benchmarks/{benchmark_run_id}
```

Human annotations are saved through:

```text
POST /api/evaluations/annotations
```

The evaluation workspace:

```text
GET /api/evaluations/{benchmark_run_id}
```

returns benchmark outputs, evaluator-visible `evaluation_reference`, saved annotations, and:

```json
{
  "metrics": {
    "status": "pending_formula_freeze",
    "results": null
  }
}
```

Metric formulas are intentionally not hardcoded before literature/supervisor freeze.

## 8. Mock vs real LLM

Default:

```text
GENERATION_MODE=mock
```

Mock mode validates API plumbing and method isolation only. It is **not valid thesis experiment output**.

For OpenAI mode:

```powershell
$env:GENERATION_MODE = "openai"
$env:OPENAI_API_KEY = "YOUR_API_KEY"
$env:OPENAI_MODEL = "gpt-4.1-mini"
uvicorn app.main:app --reload
```

For a frozen benchmark, keep the same provider/model/version/temperature/max-output settings across B1/B2/B3/M1.

## 9. Provisional rules

The following are still provisional and must be profiled/frozen before held-out evaluation:

- sparse-evidence thresholds;
- consistent-growth/decline minimum KPI count;
- final cancellation-pressure rule/threshold;
- scenario-specific `target_refs`;
- final Page 4 metric formulas.

## 10. Tests

```powershell
python -m pytest -q
```

Current suite verifies:

- Page 1 validation and persistence;
- six KPI formulas;
- comparison logic;
- canonical snapshot validation;
- reporting-condition details + deterministic context;
- zero baseline;
- filtered-scope forbidden claim;
- B1/B2/B3/M1 isolation;
- no `evaluation_reference` leakage;
- summary-run retrieval;
- single-KPI projection;
- benchmark persistence;
- annotation persistence;
- evaluation workspace;
- Swagger endpoint presence.

## 11. Repository layout

```text
app/
  main.py
  schemas.py
  analytics.py
  generation.py
  storage.py

docs/
  technical/
  research/

sample_data/
  retail_demo.csv

tests/
  test_api.py
```

`runtime_data/` is generated locally and ignored by Git.
