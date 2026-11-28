# P04-graded-v2 Auto evaluation pipeline

This pipeline evaluates an **already saved English run**. It does not generate or rewrite a summary. The first stage uses the reference-blind extractor in `app.v2.auto_pilot`; deterministic span resolution and snapshot checks remain there. The separate `p04-auto-ef-judgment-v2` stage receives the frozen reference, anchors, full original summary, claim records and available evidence. It assesses every expected fact, including facts missed by extraction. Unresolved or invalid assessments remain incomplete; grade zero is permitted for either a confirmed omission or present content proven unusable by the anchors. Exact summary spans, EF/claim IDs, grades, qualification IDs and evidence IDs are validated in the backend.

Claim processing records nonfactual/context-only exclusions and semantic duplicates separately from the active factual set. Duplicates are excluded from factual denominators only when their material context matches a canonical claim. A nonempty output with no extracted or recovered factual claims cannot be declared fully segmented merely because the evaluator returned valid JSON. Deterministic contradictions remain authoritative; semantic disagreement is recorded or left unresolved rather than silently changing verification.

### Judgment response contract

Judgment prompt/cache identity is versioned independently from the extraction prompt. Quotes must copy summary text exactly; canonical KPI labels belong in semantic fields. `recovered_claims` may be empty and is reserved for factual assertions the extractor genuinely missed. Existing AC claim IDs should be assessed in place. Backend `NEEDS_REVIEW` is unresolved verification, not a factual exclusion or permission to assert support. Unresolved scope/context stays incomplete.

Factual complete assessments use the validator's classification, quantitative, numeric-status, scope-status, and citation fields. Incomplete assessments have a null classification and explicit unresolved issues. Nonfactual/context-only assessments need a nonempty `exclusion_reason`; duplicates need a canonical ID, a reason, and matching verified claim context. Citation checks cover only citations attached to that source claim, exactly once each; trusted evidence inventory IDs are separate. Grade-zero omission requires no related answer/spans plus `omission_confirmed=true`; a present answer is grade zero only when deterministically unusable. Positive grades need exact text trace, and unresolved grade policy or verification remains incomplete.

The Auto annotation uses `source=auto` and calls the same `score_evaluation` arithmetic/metric core as human P04. Only the Auto path passes `allowed_grade_sources=("auto",)`; human endpoints retain the default human/human_verified allowlist. Auto scores are reported separately and always carry `NOT_VALIDATED_AGAINST_HUMANS`. HRR is never populated by Auto. Final mode is rejected unless a separate remaining-text/retraction workflow is implemented; changing a mode flag is not sufficient.

## Inputs and provider

Each run needs a saved snapshot, its processed dataset intact, and exactly one matching frozen P04 reference in `graded_references_v2` (or an explicit reference version when multiple versions exist). Snapshot, dataset hash, question and scenario identities are checked. A pending or mismatched reference fails without substitution. Reference EF weights, anchors and answers are never passed to generation.

The current evaluator transport is implemented by `provider_a` (`MISTRAL_API_KEY`, optional `MISTRAL_MODEL`). The default mock and other providers without `generate_evaluator` cannot perform a live evaluator stage. Set a valid evaluator output budget with `AUTO_EVALUATOR_MAX_OUTPUT_TOKENS` (512–4096). Live evaluation makes separate extraction and semantic-judgment calls; do not run it without intending those provider calls.

## Commands (PowerShell, repository root)

```powershell
# Single saved run; writes a new file and refuses to overwrite an existing path.
$env:GENERATION_PROVIDER = "provider_a"
Push-Location backend
.\.venv\Scripts\python.exe -m app.v2.auto_evaluation_cli --run-id run_0123456789abcdef --output ..\auto_reports\run_0123456789abcdef.json
Pop-Location

# Batch manifest: {"run_ids":["run_...","run_..."]}; each run failure is isolated.
Push-Location backend
.\.venv\Scripts\python.exe -m app.v2.auto_evaluation_cli --batch-manifest ..\auto_batch.json --output ..\auto_reports\batch_01.json
Pop-Location

# Offline, compatible cache only; without matching extraction and judgment cache, EF remains incomplete.
Push-Location backend
.\.venv\Scripts\python.exe -m app.v2.auto_evaluation_cli --run-id run_0123456789abcdef --offline --output ..\auto_reports\run_offline_01.json
Pop-Location

# Replay from an existing pipeline report without overwriting it.
Push-Location backend
.\.venv\Scripts\python.exe -m app.v2.auto_evaluation_cli --replay-report ..\auto_reports\run_0123456789abcdef.json --output ..\auto_reports\replay_01.json
Pop-Location
```

`--output` is optional. Pipeline records are stored append-only under `auto_evaluations_v2`; raw evaluator judgment responses are cached under `auto_eval_cache_v2`, keyed by stage/prompt/config/input/reference hashes. The v2 evaluator, prompt and report identifiers intentionally make older v1 judgments/reports incompatible with the corrected processing rules; they remain stored as history and are not silently reinterpreted. Incompatible cache entries do not replay. `--offline` makes zero provider calls and returns incomplete/pending judgments if a compatible cache is unavailable. The original run and prior report remain unchanged.

The authenticated API routes use `X-Evaluator-Key`:

- `POST /api/evaluations/graded/auto-evaluate` with `{ "run_id": "...", "offline": false, "reference_version": "..." }`.
- `POST /api/evaluations/graded/auto-evaluate/batch` with `{ "run_ids": ["..."], "offline": false }`.
- `GET /api/evaluations/graded/auto-evaluations?format=json|csv` and `/graded/auto-evaluations/{evaluation_id}`.
- `GET /api/evaluations/graded/auto-reports/summary?format=json|csv` aggregates only Auto cohorts, separated by dataset/reference/evaluator/mode.

## Limits

Automatic judgments depend on the evaluator's semantic accuracy and are not validated against human ratings. Unresolved extraction, ambiguous context, failed calls, unsupported semantics, missing reference policy or invalid model output remain incomplete/pending. Auto style preference and HRR remain unassessed. Existing historical P04 templates and canonical scorer were not present, so parity is unverified. Fixture tests are contract plumbing only, not five-scenario real-output pilot evidence.
