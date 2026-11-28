# Current migration: approved question-oriented BE

- New primary `/api` routes use snapshot schema 2.0 and method version 2.0.
- Historical routes moved to `/api/v1`, protected by `X-Evaluator-Key`; existing
  dataset upload is shared. No persisted v1 data is rewritten.
- `app/v2/` contains separate analytics/views, generation, facts, tools, evaluator
  metrics and API schemas. It reuses the existing deterministic KPI engine.
- Five approved specifications are copied verbatim to `docs/approved/`.
- The FE is not changed by this migration. New integration contract:
  `docs/technical/backend_v2.md`; generated schema: `docs/technical/openapi_v2.json`.
- Candidate ranking/metric/stopping policies are implementation choices recorded
  explicitly; real benchmark/protocol freeze remains an evaluator decision.

---

Historical migration notes follow:

# Migration Notes — Friend Backend → Unified Canonical Backend v2

This package uses the uploaded `KLTN_6_API_Swagger_FastAPI.zip` as the base and keeps its working Page 1–2 logic where compatible.

## Page 1–2 changes

- Added canonical Pydantic output models, including `AnalyticalSnapshot`.
- `/api/analytics` and snapshot GET now validate/return the shared canonical schema.
- `AnalyticsRequest` now uses canonical nested `scenario: {scenario_id, target_refs} | null`.
- `ReportingCondition` now uses `severity` + `applies_to` instead of `supporting_refs`.
- `missing_customer_id.details` now includes `eligible_rows`, missing count/rate and coverage rate.
- `non_c_negative_adjustment.details` now includes `adjustment_value`.
- `unequal_period_coverage` now compares effective calendar coverage clipped to dataset boundaries, not observed transaction-date counts.
- Derived context now uses deterministic templates containing actual condition details.
- `context.user_provided` is `object | null`, with snapshot default `null`.
- `forbidden_claim_types` is now a list of `{type, description}` objects.
- Evidence canonical field remains `type`.
- Evaluation-reference qualifications are evaluator-facing rules, not copies of generic warning messages.
- Upload response now exposes canonical columns, transformations, and dataset metadata.

## Page 3 additions/replacements

- Canonical B1/B2/B3/M1 projection rules.
- Structured JSON output contract: `summary + claims[].supporting_refs`.
- Persist exact prompt, generation input, raw output, parsed output and model config.
- Added `GET /api/summaries/runs/{run_id}`.
- Added optional unverified `user_context` storage for interactive Page 3.
- Main benchmark excludes user-provided context.

## Page 4 additions/replacements

- Benchmark persists all four runs from the same frozen snapshot.
- Added `GET /api/benchmarks/{benchmark_run_id}`.
- Human annotation persistence retained and tightened to canonical labels/targets.
- Added `GET /api/evaluations/{benchmark_run_id}` returning benchmark, evaluator-only reference, annotations, and metric status.
- Metrics remain `pending_formula_freeze`; no unapproved formulas are hardcoded.

## Validation

Current automated test suite: **10 passed**.
