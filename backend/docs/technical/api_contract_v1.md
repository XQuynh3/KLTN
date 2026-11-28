# API Contract v1

Base prefix: `/api`.

## GET /health
```json
{"status":"ok"}
```

## POST /api/datasets/upload
Multipart form: `file=<csv>`.
Responsibilities: CSV-only, required-column validation, alias normalization, basic type checks, preserve abnormal rows unless rulebook says otherwise, persist processed dataset, return `dataset_id`.

Success shape:
```json
{
  "dataset_id":"dataset_001","file_name":"online_retail.csv","status":"ready",
  "validation":{"row_count":525461,"missing_values":{},"duplicate_rows":0,"type_issues":[],"rule_violations":[]},
  "preprocessing":{"processed_row_count":525461,"canonical_columns":[],"transformations":[]},
  "metadata":{"dataset_start":"2009-12-01","dataset_end":"2010-12-09"}
}
```
Minimum domain error codes: `INVALID_FILE_FORMAT`, `EMPTY_DATASET`, `CSV_PARSE_ERROR`, `MISSING_REQUIRED_COLUMNS`, `TYPE_VALIDATION_ERROR`, `DATASET_SAVE_ERROR`.
Canonical error envelope:
```json
{"error":{"code":"MISSING_REQUIRED_COLUMNS","message":"Required columns are missing.","details":{"missing_columns":["InvoiceNo","Quantity"]}}}
```

## POST /api/analytics
Request:
```json
{
  "dataset_id":"dataset_001",
  "scope":{"analysis_period":{"start":"2010-01-01","end":"2010-01-31"},"comparison_enabled":true,"comparison_period":{"start":"2009-12-01","end":"2009-12-31"},"filters":{"country":null,"product":null}},
  "scenario":null
}
```
Optional scenario: `{"scenario_id":"S38","target_refs":["CMP01","PAT01"]}`.
Response: `{"snapshot_id":"snap_001","analytical_snapshot":{}}`, where snapshot conforms to canonical schema.

## GET /api/snapshots/{snapshot_id}
Returns persisted frozen AnalyticalSnapshot. Must not silently recalculate.

## POST /api/summaries/generate
Request:
```json
{"snapshot_id":"snap_001","method":"B1","summary_scope":{"type":"entire_analysis","kpi_id":null},"user_context":null}
```
Method: `B1 | B2 | B3 | M1`. `user_context`: `string | null`.
Response:
```json
{"run_id":"run_001","snapshot_id":"snap_001","method":"B1","summary":"...","claims":[{"text":"...","supporting_refs":["CMP01"]}],"provider":"google","model":"example-model","prompt_version":"v1"}
```

## GET /api/summaries/runs/{run_id}
Returns full SummaryRun including prompt, generation input, raw output, parsed summary/claims, model metadata, timestamp.

## POST /api/benchmarks/run
Request: `{"snapshot_id":"snap_001"}`.
Runs B1/B2/B3/M1 on the same snapshot/model/config, excludes user context, never leaks evaluation_reference.
Response: `{"benchmark_run_id":"bench_001","snapshot_id":"snap_001","runs":[]}`.

## GET /api/benchmarks/{benchmark_run_id}
Returns persisted benchmark and four method runs.

## POST /api/evaluations/annotations
Saves human claim/expected-fact/qualification/traceability labels for a benchmark run/method.

## GET /api/evaluations/{benchmark_run_id}
Returns benchmark outputs, evaluator-visible evaluation_reference, saved annotations, and metric status/results.
Before metric formulas freeze, use an explicit status such as `pending_formula_freeze`.

## Future, not frozen
`POST /api/evaluations/calculate` may be added only after metric formulas are frozen.

## Validation
Use HTTP 422 for Pydantic request validation. Use a consistent error envelope for domain/storage errors where practical.
