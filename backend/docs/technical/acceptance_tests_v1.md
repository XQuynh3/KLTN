# Backend Acceptance Tests v1

## Page 1
- valid CSV succeeds;
- non-CSV rejected;
- empty dataset rejected;
- missing required columns rejected;
- aliases normalized;
- numeric/date parsing checked;
- duplicate/abnormal rows reported, not silently removed unless ruled;
- processed dataset reloads by dataset_id.

## KPI
Test all six KPI eligibility rules, including KPI02 sum-of-absolute line values and KPI03 preservation of non-C negative adjustments.

## Comparison
Test increase/decrease/unchanged, positive over zero baseline, zero/zero baseline, zero after positive baseline, `/abs(comparison)` formula, and no comparisons when disabled.

## Reporting conditions
Test zero baseline; missing CustomerID with rate/coverage; partial period at dataset boundary; unequal effective calendar coverage (not observed transaction-date count); configurable sparse evidence; non-C adjustment with row count and adjustment value.

## Patterns
Test volume-value divergence, conflicting signal, consistent growth, consistent decline, and cancellation pressure once final rule is frozen.

## Snapshot/schema
- validates against canonical Pydantic model;
- user_provided is object or null, never list;
- ReportingCondition uses `applies_to`;
- Evidence uses `type`;
- ForbiddenClaimType is `{type, description}`;
- persisted snapshot reloads unchanged.

## Generation isolation
B1 = scope+kpis+comparisons only.
B2 adds derived_patterns+evidence only.
B3 adds reporting_conditions+derived_context only.
M1 adds both treatment groups.
All methods exclude evaluation_reference.

## Page 3
Valid snapshot generates run; invalid snapshot rejected; run GET returns exact prompt/input/raw output; single_kpi filters deterministically; supporting refs are visible in input; user context is unverified; benchmark excludes user context.

## Page 4
One benchmark uses one snapshot; all four methods share model/config; outputs persist; evaluation workspace exposes evaluation_reference only to evaluator; annotation save/reload works; metrics stay pending until formulas freeze.

## End-to-end smoke
```text
POST /api/datasets/upload -> dataset_id
POST /api/analytics -> snapshot_id
GET /api/snapshots/{snapshot_id}
POST /api/summaries/generate -> run_id
GET /api/summaries/runs/{run_id}
POST /api/benchmarks/run -> benchmark_run_id
GET /api/benchmarks/{benchmark_run_id}
POST /api/evaluations/annotations
GET /api/evaluations/{benchmark_run_id}
```
