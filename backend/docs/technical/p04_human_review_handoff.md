# P04 DEV human review handoff

Workspace contract: `p04-human-review-workspace-v1`. Official metric computation remains in the shared backend P04 scorer. Bundles are offline review inputs and do not include source datasets or credentials.

## Windows setup

From PowerShell at the repository root:

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set a private `EVALUATOR_API_KEY` in `backend\.env` for API/UI access. Provider credentials are not needed for review, scoring, import, or export. The app uses `DATA_DIR` from the existing environment loader; set `DATA_DIR` to a writable review store before starting when you want a separate imported copy.

## Import the five-case bundle

Copy `p04-dev-review-bundle-v1-full-history.json` into a local handoff folder, then:

```powershell
Set-Location backend
$env:DATA_DIR = (Join-Path $PWD 'review_data')
.\.venv\Scripts\python.exe -m app.v2.review_cli import-bundle --input .\pilot_exports\retail_ii_dev_b1_20261120T091636Z\p04-dev-review-bundle-v1-full-history.json
```

The import validates output, snapshot, and frozen-reference hashes and preserves immutable IDs. It includes the saved summaries, frozen reference anchors, available snapshot evidence, compatible Auto reports, and saved review records. The source dataset is needed only to regenerate output or recompute analytical views from raw data.

## Start the workspace

In one PowerShell window:

```powershell
Set-Location backend
$env:DATA_DIR = (Join-Path $PWD 'review_data')
 .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

In another:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open the printed Vite URL, enter the configured evaluator key and a distinct annotator ID, and load the DEV cases. Review the exact saved English output. Record HRR before the frozen reference/evidence unlocks. Annotate claims and EFs independently, save drafts as needed, then submit. A later revision requires an explicit reason and is recorded separately. Auto results stay hidden until the independent submission is saved and the reviewer selects **Reveal Auto & compare**.

## CLI review and submission

From `backend` with `DATA_DIR` pointing to the chosen review store:

```powershell
.\.venv\Scripts\python.exe -m app.v2.review_cli cases
.\.venv\Scripts\python.exe -m app.v2.review_cli case <run_id> <annotator_id>
.\.venv\Scripts\python.exe -m app.v2.review_cli save-hrr --input .\review_inputs\hrr.json
.\.venv\Scripts\python.exe -m app.v2.review_cli save-draft --input .\review_inputs\draft.json
.\.venv\Scripts\python.exe -m app.v2.review_cli submit --input .\review_inputs\annotation.json
.\.venv\Scripts\python.exe -m app.v2.review_cli compare <run_id> <annotator_id>
```

Input JSON must use the versioned contract and identity fields. The CLI uses the same schemas, persistence, validation, and scorer as the API.

## Export

```powershell
.\.venv\Scripts\python.exe -m app.v2.review_cli export-bundle-set --output .\exports\p04-dev-review-bundle-v1.json
.\.venv\Scripts\python.exe -m app.v2.review_cli export-annotations --output .\exports\annotations.json
.\.venv\Scripts\python.exe -m app.v2.review_cli export-scores --output .\exports\scores.json
.\.venv\Scripts\python.exe -m app.v2.review_cli export-comparisons --output .\exports\comparisons.json
```

CLI exports use create-only output files; choose a new path for each run. Exports contain review records and provenance, never provider credentials or `.env` files. Do not include virtual environments, `node_modules`, caches, or raw dataset files in teammate handoffs.

## Human–Auto claim alignment

Comparison responses identify the derived alignment policy as `p04-claim-alignment-boundary-normalization-v1`. This policy affects only Human–Auto claim correspondence; it does not modify saved annotations, source text, spans, grades, or scores.

The matcher first looks for an exact match using the validated run/output/snapshot/reference identity, exact canonical offsets, and exact source text. If none exists, it may match after trimming outer whitespace and **one** sentence-final punctuation character (`.`, `?`, `!`, `。`, `？`, or `！`). The resulting normalized offsets must identify the same occurrence in the same original output, and the remaining content must be identical. Competing candidates remain ambiguous. Original Human and Auto offsets and text are returned for audit.

This is a boundary-only comparison rule. It preserves internal punctuation, decimal points, signs, percentages, units, negation, entities, and all other wording. It does not identify equivalent propositions, paraphrases, or semantic entailment; those require separate review. An unmatched or ambiguous row is not by itself a semantic omission.

## Experiment audit bundle field guide

New single-case handoffs use bundle version 2 and audit schema `p04-experiment-audit-v1`. The existing endpoint and frontend download flow remain the export path:

```text
GET /api/evaluations/graded/workspace/bundles/{run_id}?annotator_id={annotator_id}
```

The bundle manifest binds the run, output, snapshot, frozen reference, evidence, included Auto report IDs, and the audit artifact manifest by hashes. Evidence includes frozen snapshot/reference items plus exact run-supplied selected facts and tool-result views referenced by generated claims. Import validates these hashes and the case identity before storing the records. The source dataset is referenced by its exact filename/ID and hash but is not embedded.

Auto judgment payloads are gated by the exact run, output, reference, and requesting annotator's complete strict Human submission. Before that gate opens, the bundle omits Auto reports and redacts Auto payloads inside cache records and diagnostics, marks each redacted field with its withholding reason, and includes the gate state/count in the audit manifest. Import validates the redacted artifact hashes and skips withheld cache/diagnostic payloads so a partial record cannot become a reusable cache entry. Once the submission exists, the bundle includes the full cache and diagnostic audit payloads. QR/Clarity retain the compatibility field `human_rating_record`, with `source=auto_judgment` and `rating_provenance` identifying evaluation and judgment stage on Auto copies; Human QR/Clarity remain `human_annotation`, and HRR stays Human-only.

| Information | Bundle field |
| --- | --- |
| Actual baseline/provider/model and case identities | `case.experiment_audit.identity` |
| B1/B2 final request or each B3 planner step plus final realization | `case.run.experiment_trace.requests` and `case.experiment_audit.generation.requests` |
| Adapter-level messages, response format, limits, serialized request hash, response ID, response, and usage | Each request's `request_audit` |
| Prompt/template version and content hash; stage input; parsed result; validation result; attempt IDs and timing | Each generation request trace |
| Auto extraction and judgment prompts, supplied evidence/reference identity, raw and parsed responses, validation, cache/replay provenance | New stage traces: `case.auto_reports[*].request_ledger.requests[*]`; consolidated under `case.experiment_audit.auto_evaluations[*].request_ledger`. Legacy reports may have `status=partial_historical_trace`, an empty `requests` array, and stage usage/version only. |
| Fresh Auto usage, attempts, replay/reuse and original usage | Each Auto report's `request_ledger.fresh_resources` and `reused_resources` |
| Complete B3 totals without counting mirrored trace copies | `case.run.experiment_trace.resource_ledger`; this ledger reads the canonical request list once |
| Score numerators, denominators, status, formula, EF/QL/claim/citation contributors, evidence links, and identity | Auto `score_detail` and Human annotation `score_detail`; normalized copies are in `case.experiment_audit.auto_evaluations[*].metric_details` and `human_metric_details` |
| Original output, frozen rubric, evidence, Human annotations, HRR and historical Auto reports | `case.run`, `snapshot`, `frozen_reference`, `evidence`, `human_annotations`, `hrr_records`, and `auto_reports` |
| Provider error records referenced by request/run diagnostics | `case.experiment_audit.provider_diagnostics` |
| Storage records used by an Auto cache hit | `case.experiment_audit.auto_stage_cache_records` |
| Logical paths and hashes for included source artifacts | `case.experiment_audit.artifact_manifest` |

Token context limits, application input budgets, cost, and historical prompts are reported as unknown/unavailable when the source did not record them. Missing token usage is not treated as zero. Reused or replayed stages are not charged as fresh usage. Generation and Auto resources stay in separate ledgers. The Auto report remains separate from Human annotations and HRR.

The shared final-answer contract is versioned as `p04-shared-answer-contract-v1` and the prompt as `question-summary-v2.3`. For future generated ranking answers it requests ranks, entities, values, units, period, and evidence in the answer itself. Baseline preparation remains distinct: B1 direct prepared input, B2 question-focused selected facts, and B3 allowlisted planning/tool observations followed by final realization. Existing runs and frozen references are not retrofitted. Historical traces that were not persisted are explicitly marked unavailable; their prompts and usage are not reconstructed.

## Pilot status

Four B1 summaries are completed and S03 generation remains failed. Existing partial Auto reports remain partial and unavailable metric values remain null. No human labels are included or implied. This software enables human review and comparison; human validation and live B1/B2/B3 experiments are still pending.
