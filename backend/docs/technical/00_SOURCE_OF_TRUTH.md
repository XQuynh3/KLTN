# Backend source of truth: question-oriented v2

The five files under `../approved/` supersede historical B1/B2/B3/M1 generation,
snapshot and evaluation contracts wherever they conflict. The executable API
mapping and explicit implementation policies are documented in
[backend_v2.md](backend_v2.md). The deterministic KPI engine retains dictionary
v1.1 until a separate approved dictionary change. Generation and evaluator
schemas/storage/API payloads are separate. The historical contract below applies
only to operator-protected `/api/v1/*` and legacy stored runs.

---

# Thesis Backend Source of Truth — v1

## Purpose
This folder freezes the shared technical contract for Page 1–4.

## Precedence
If documents conflict, use this order:
1. `canonical_schema_v1.md` — field names, types, enums, nesting.
2. `analytical_rulebook_v1.md` — deterministic analytical logic.
3. `api_contract_v1.md` — endpoint request/response contracts.
4. `generation_method_contract_v1.md` — B1/B2/B3/M1 projections and LLM isolation.
5. `integration_contract_v1.md` — ownership and merge rules.
6. `acceptance_tests_v1.md` — minimum integration tests.
7. Research docs (`experiment_plan_v1.1.md`, `kpi_dictionary_v1.1.md`, `scenario_catalogue_v1.1.md`) explain research intent.

No implementation may silently change a frozen contract. Version the document and coordinate both developers when a shared contract changes.

## Shared architecture
```text
Page 1 CSV -> dataset_id
Page 2 dataset_id + scope -> AnalyticalSnapshot + snapshot_id
Page 3 snapshot_id + method -> LLM -> run_id + summary
Page 4 same snapshot_id -> B1/B2/B3/M1 -> annotation -> metrics
```

## Non-negotiable boundaries
- One FastAPI backend, not separate Page 1–2 and Page 3–4 services.
- Page 3–4 consume `snapshot_id`/`AnalyticalSnapshot`; they do not recalculate Page 1–2 analytics.
- `evaluation_reference` is evaluator-only and never enters the LLM prompt.
- B1/B2/B3/M1 use the same snapshot/model/version/config/output contract.
- User-provided context is unverified and excluded from the main benchmark.
