# Retail Analytical Summary Backend

The primary API now implements the five approved question-oriented BE specifications.
Read [the v2 flow and FE API contract](docs/technical/backend_v2.md) before integration.
Approved source documents are in [docs/approved](docs/approved).

## Run locally

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:GENERATION_PROVIDER = "mock"
$env:EVALUATOR_API_KEY = "choose-a-local-evaluator-key"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Swagger: http://127.0.0.1:8000/docs. OpenAPI: `/openapi.json`.
Use `GENERATION_PROVIDER=provider_b` with the existing Groq configuration for real
LLM generation, or `openai` with the existing OpenAI configuration. Provider A
remains unimplemented. Mock output is for plumbing only, never thesis results.
Secrets stay in environment variables or local `.env`; do not put keys in the FE.

## New flow

1. Upload CSV using `POST /api/datasets/upload`.
2. Load `GET /api/scenarios`, then `POST /api/experiments/prepare` with
   `dataset_id`, `scenario_id` and `catalogue_hash`. This freezes inputs only.
3. Author independent evaluator reference before observing outputs.
4. Generate B1/B2/B3 or run a three-method benchmark.
5. Annotate complete summaries through the evaluator API and inspect pilot metrics.
6. Freeze reviewed protocol, reference and method configuration before HELD-OUT.

The routes above retain the legacy pilot-v1 binary annotation contract. P04 graded
coverage is a separate protocol and storage family; see
[evaluation_p04_graded_v2.md](docs/technical/evaluation_p04_graded_v2.md) for the
versioned reference/annotation routes, HRR ordering, JSON/CSV exports, and offline
CLI. Do not migrate old boolean coverage labels into P04 grades.

B1 receives scoped tables without precomputed interpretations. B2 generates and
ranks candidate facts. B3 uses an actual result-dependent planner/tool loop with
allowlisted Python analytics. EvaluationReference is a separate object/API.
The FE now implements Dataset -> Experiment Setup -> Baseline Results.
Page 2 freezes experiment inputs; Page 3 runs actual baseline API calls and shows
returned facts/counts/traces. S05 remains unavailable until its scope is profiled.

## Tests

```powershell
python -m pytest -q --basetemp=.pytest_local_run
```

Tests explicitly select mock providers. HTTP transport tests simulate the provider
response without calling a paid LLM API. Windows sandbox environments may need
loopback socket access for TestClient/asyncio. The old API tests now target
`/api/v1` with an evaluator key; new tests exercise the primary `/api` flow.

## Migration

The old implementation and stored v1 outputs are retained under evaluator-protected
`/api/v1/*`; M1 exists only there. Storage for v2 snapshots, references, runs,
benchmarks, protocols and annotations is separate, so old records are not relabeled
or overwritten. CSV upload is shared. For historical documentation see
[the archived README](docs/legacy/backend_readme_v1.md).

For a FE hosted on another local origin, set comma-separated `CORS_ALLOWED_ORIGINS`.
Defaults remain localhost/127.0.0.1 on port 5173.
