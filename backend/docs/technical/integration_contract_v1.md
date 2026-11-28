# Backend Integration Contract v1

## 1. One backend
Use one repo and one FastAPI backend:
```text
llm-retail-summary-reliability/
├── frontend/
├── backend/app/{api,core,models,services,storage}/
├── backend/tests/
├── docs/
└── README.md
```
Do not create separate Page 1–2 and Page 3–4 services.

## 2. Ownership
Developer A (Page 1–2): upload/validation/preprocessing, dataset persistence, six KPIs, comparisons, five patterns, six reporting conditions, derived context, evidence, evaluation reference, snapshot persistence, deterministic tests.

Developer B (Page 3–4): method projections, prompts, LLM provider, run persistence, benchmark, annotation persistence/workspace, later metric calculation.

## 3. Shared ownership
Coordinate every change to `backend/app/models/schemas.py`, `docs/canonical_schema_v1.md`, and `docs/api_contract_v1.md`.

## 4. Integration boundary
Page 1 -> `dataset_id`; Page 2 -> `snapshot_id + AnalyticalSnapshot`; Page 3/4 consume `snapshot_id`.
Page 3–4 must not depend on Page 1–2 internal services. Page 1–2 must not depend on Page 3–4 model/prompt internals.

## 5. Branch strategy
Recommended:
```text
dev
├── feat/backend-page1-page2
└── feat/backend-page3-page4
```
Merge by PR. Avoid copying entire backend folders over each other.

## 6. Conflict rule
If code and docs disagree, follow source-of-truth precedence or explicitly version the contract. Do not silently choose a different schema.

## 7. Integration acceptance
Success means Page 1 returns dataset_id; Page 2 returns a schema-valid frozen snapshot; GET snapshot reloads unchanged; Page 3 runs B1/B2/B3/M1 without adapters; Page 3 never sees evaluation_reference; Page 4 can access evaluation_reference for annotation; tests pass.
