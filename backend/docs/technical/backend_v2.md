# Question-oriented backend v2: implementation and FE integration

This is the implementation contract for the five approved files in `../approved/`.
The API application version is 3.0.0; new snapshot and method versions are 2.0.
The historical implementation is retained under `/api/v1`, not used by new methods.

## End-to-end flow

```text
CSV upload -> frozen processed source / dataset_id
Catalogue scenario + dataset_id -> freeze-only experiment / snapshot_id
  question + scope + source hash + deferred preparation recipe; no analytics
Page 3 materializes authorized analytical input when each baseline runs
  B1: question + prepared tables -> one realization call
  B2: deterministic candidate facts -> lexical cosine ranking -> Top-N -> realization
  B3: planner -> validated tool -> latest table/history -> planner -> ... -> realization
Independent evaluator reference -> benchmark B1/B2/B3 -> human atomic annotations
  -> per-annotator metrics -> disagreement review / grouped reports
```

Snapshot v2 is stored in `snapshots_v2`. Evaluation references are stored separately
in `evaluation_references_v2` and are never joined into generation data. No old
snapshot/run is rewritten. M1 is invalid on new endpoints. Existing KPI arithmetic
and preprocessing remain in use; the KPI dictionary version is **v1.1**, not a
newer dictionary inferred from unrelated documents.

## Routes for the new FE

| Method | Route | Request / result |
|---|---|---|
| POST | `/api/datasets/upload` | CSV multipart `file`; existing upload contract |
| GET | `/api/scenarios` | Independent generation-only catalogue, available before snapshots |
| POST | `/api/experiments/prepare` | `dataset_id`, `scenario_id`, `catalogue_hash`; freeze-only snapshot |
| POST | `/api/analytics` | Advanced/ad-hoc preparation with explicit GenerationScenario; retains eager views |
| GET | `/api/snapshots/{snapshot_id}` | Frozen generation-visible snapshot only |
| POST | `/api/summaries/generate` | `snapshot_id`, `method`, optional `config` |
| GET | `/api/summaries/runs/{run_id}` | Full persisted v2 run / failure trace |
| POST | `/api/benchmarks/run` | `snapshot_id`, optional `config`; B1/B2/B3 |
| GET | `/api/benchmarks/{benchmark_run_id}` | Benchmark manifest and run IDs |
| PUT/GET | `/api/evaluations/references/{snapshot_id}` | Evaluator-only reference |
| POST | `/api/evaluations/protocols` | Explicit protocol definition and freeze status |
| GET | `/api/evaluations/protocols/{protocol_id}` | Saved immutable protocol |
| POST | `/api/evaluations/annotations` | Human annotation independent of model claim segmentation |
| GET | `/api/evaluations/{benchmark_run_id}` | Reference, outputs, annotations, metrics, pilot disagreements |
| GET | `/api/evaluations/reports/summary` | `split=DEV|HELD-OUT`, `final_only=true|false` |

All evaluator routes require `X-Evaluator-Key` matching the server-side
`EVALUATOR_API_KEY`. Missing server configuration returns 503; missing/wrong
header returns 403. Do not bundle this key in a public generation FE. A separate
trusted evaluator workspace/operator can supply it. This shared-key boundary is
for the local thesis application, not a full multi-user identity system.

All `/api/v1/*` endpoints require the evaluator key because historical responses
can contain evaluator references. Upload and `/health` remain shared. Historical
method/projection semantics have not been relabeled as the new methods.

## Prepare Experiment: primary FE flow

Page 2 fetches `/api/scenarios` and renders the backend question/type/scope.
The catalogue is independent of stored snapshots and contains no expected facts.
It provides a version/hash; S01-S04 have locked pilot scopes, while S05 is disabled
because the approved document leaves its real-data scope pending. Catalogue locks
are experiment input locks, not a claim that the research protocol is frozen.

```json
{
  "dataset_id": "dataset_<returned-id>",
  "scenario_id": "S03",
  "catalogue_hash": "<hash returned by GET /api/scenarios>"
}
```

POST this to `/api/experiments/prepare`. The server resolves the definition;
client-authored question/scope/reference overrides are rejected. A stale catalogue
hash returns 409. The prepared snapshot freezes source hash, question, authorized
scope and preparation recipe. `queryable_views` and `data_quality` are empty and
`analytical_primitives.materialization=deferred`. No KPI/table/fact/planner work
runs at this point. Page 3 materializes B1/B2 analytical tables separately from
the frozen source; B3 materializes through the controlled runtime. The snapshot
itself stays unchanged after any baseline run.

FE context contains `datasetId`, `snapshotId`, `scenarioId`, `questionId`,
`question`, `questionType`, `start`, `end`, optional comparison dates, `country`
and `product`. Session storage keeps the dataset/snapshot IDs; refresh restores
the authoritative context from BE. Replacing the dataset or changing scenario
invalidates prior context/results. Generation calls are sequential with distinct
loading/errors/results per method. A failed method does not hide successful runs.

Page 3 calls `/api/summaries/generate` once for each of B1/B2/B3 with the **same
snapshot_id**, without requiring EvaluationReference. It does not use the
evaluator benchmark endpoint. Individual Generate/Regenerate/Retry buttons call
the same endpoint with only the chosen `method`, preserving other methods' runs.
There is no Generate All action in Page 3; each click requests one method.
Generation controls are locked while a request is pending. A rate-limit response is retried only on an explicit button click.
Returned `candidate_fact_count`, `selected_facts`,
`operation_count`, `planner_step_count` and `operation_trace` are serialized from
actual run data. `operation_count` counts successful analytical operations,
**excluding finish**; the full trace/planner step count includes finish and any
failed planner step. Old `candidate_facts`, `selected_fact_ids` and full
`operation_history` remain available for auditing. Run data is labeled mock only
when the backend actually reports `is_mock=true`; FE has no hard-coded answers,
facts, counts or operation sequences.

## Advanced/ad-hoc snapshot preparation

The existing `/api/analytics` remains available for explicit GenerationScenario
preparation and tests; it is not the Page 2 Prepare Experiment action. It can
materialize numeric tables eagerly using this body:

```json
{
  "dataset_id": "dataset_<returned-id>",
  "generation_scenario": {
    "scenario_id": "S03",
    "question_id": "Q003",
    "question": "What was the monthly Gross Positive Sales Value trend during Q1 2011?",
    "question_type": "trend",
    "role_goal": "Understand monthly movement across the quarter.",
    "scope": {
      "analysis_period": {"start": "2011-01-01", "end": "2011-03-31"},
      "comparison_enabled": false,
      "filters": {"country": null, "product": null},
      "permitted_groupings": ["none", "month", "country", "product"]
    },
    "preparation": {
      "version": "views-v2.0",
      "kpi_ids": ["KPI01"],
      "group_by": "month"
    }
  }
}
```

Question families: `overview`, `trend`, `comparison`, `ranking`, `mixed_signal`,
`data_quality`. Select/freeze the appropriate preparation explicitly, rather than
using the expected answer to choose it. For example: overview `none`, trend
`month`, country ranking `country`, product ranking `product`. Comparison and
mixed-signal scenarios supply both periods and the relevant KPI IDs.

Dates are **inclusive calendar dates**, consistently with the retained KPI engine;
the whole final day is included. Internally tools do not change these semantics.
The product filter accepts stock code or exact description, matching the engine.
Grouping by product uses stock code. Unknown grouping values are rejected.

The response contains `identity`, `generation_scenario`, `frozen_scope`,
`analytical_primitives`, `queryable_views`, `data_quality`, `provenance`. Its
identity includes source/dictionary/preprocessing versions. Each view includes
its own scope, operation version and result hash. The persisted CSV's hash is
also frozen and checked before every run; mutations return 409.

Only selected KPI columns are included, not automatically all six cards. B1
receives raw period aggregates or tables; it does not receive computed direction,
best-month labels, ranked answer facts, or derived-pattern interpretations.
Observed data-quality signals may be shared; evaluator-required qualification
labels are never shared. Monthly views explicitly include row counts for empty
months; an empty-source aggregate does not establish real-world inactivity.
Views above 1000 groups return `VIEW_TOO_LARGE` rather than silently truncating.

## Generate and display runs

```json
{
  "snapshot_id": "snap_<returned-id>",
  "method": "B2",
  "config": {
    "version": "generation-v2.0",
    "top_n": 8,
    "max_steps": 8,
    "no_progress_limit": 2
  }
}
```

The snapshot binds the question: supplying replacement question/gold fields in
this request is rejected. To change a question/scope, create a new snapshot.
Strict nested generation models reject extra fields, including evaluator fields.

Run responses include `summary`, `claims`, `status`, `finish_reason`, exact prompt,
generation input, raw output, provider/model/config, method manifest, latency and
operation history. Optional `usage` records provider-reported tokens when present;
missing usage remains unknown. A valid claim reference is only an ID check, not
proof the model's claim is factually correct.

* B2 also returns all scored `candidate_facts` and `selected_fact_ids`. Its ranker
  is a deterministic **lexical term-frequency cosine** implementation with fixed
  retail aliases, not the paper's embedding encoder. Scores descend, then fact IDs
  ascend for ties. Candidate types include values, differences, comparisons,
  ordering and cross-signals. All values derive from the same authorized source.
  This is the approved simplified adaptation, not a reproduction of full ReFactor.
* B3 logs each planner prompt/response, action/arguments/result and observation
  hash. Its real planner uses the configured provider's JSON transport: an action
  is encoded in the `summary` string of the existing `summary`/`claims` envelope.
  It is parsed and validated against action/tool schemas; no generated code runs.
  Every later planner prompt includes the latest tables and prior operation results.
* `mock` uses a labeled state-dependent **simulator**, not an LLM planner. Every
  mock run has `is_mock=true` and is excluded from final-score eligibility. Mock
  prose is plumbing output, not a factual retail summary or experimental finding.

B3 allowlist: `filter_scope`, `aggregate_kpi`, `compare_periods`, `rank_table`,
`finish`. The current scope can only narrow; period/filter expansion is rejected.
Grouping must be permitted by the frozen scope. Ranking accepts only runtime table
references and selected numerical columns. Ties use competition ranks and group
name ascending to break display/top-k cutoff ties. Tool schemas are embedded in
the real planner input and defined in `app/v2/schemas.py`.

Stopping: `sufficient`, `unsupported_question`, `max_steps`, `no_progress`,
`hard_error`. Step exhaustion/no-progress return `partial`; invalid action/schema,
out-of-scope access and provider errors persist a failed trace with `run_id` in
the error response. No final summary is fabricated after a hard error. Insufficient
results return an explicit message. No post-generation claim revision is performed.
The controller has no automatic retries; the OpenAI SDK retry setting is also zero.

## Evaluator authoring and freeze

Create the reference **before inspecting generation outputs**. This API does not
generate gold from B2 facts or from model output. Example evaluator-only request:

```json
{
  "scenario_id": "S03",
  "snapshot_id": "snap_<returned-id>",
  "expected_facts": [
    {"fact_id": "EF01", "statement": "An independently verified expected fact",
     "weight": 3, "evidence_refs": ["view_<returned-id>"]}
  ],
  "gold_numerical_values": {},
  "required_qualifications": [],
  "unsupported_claim_types": ["causal_explanation", "profitability_claim"],
  "annotation_metadata": {},
  "split": "DEV",
  "freeze_status": "PENDING",
  "final_score_inclusion": false,
  "protocol_version": "pilot-v1"
}
```

These placeholders are not gold values. Profile the real data independently.
Every scenario retains one split across its snapshots. A reference is locked after
any generation for that snapshot, and a FROZEN reference cannot be overwritten.
At reference creation the provider/model/config, prompt/fact/view/tool versions
are captured as a manifest. FROZEN references reject changed manifests/configs.
HELD-OUT requires both the reference and a named protocol to be FROZEN, even when
using the single-generation endpoint rather than the benchmark runner.

To freeze a protocol, POST `/api/evaluations/protocols` with a unique `version`,
`freeze_status`, `reviewed_by`, and explicit `segmentation_guidelines`,
`numerical_guidelines`, `scope_guidelines` (each at least 20 characters). The
response stores the precise implemented formula policies below and a hash.
Existing protocol versions cannot be overwritten; revisions use a new version.
The API can record an operator's freeze decision; tests do not imply supervisor
approval or protocol validity. Unfrozen DEV results remain `pilot_not_frozen`.

Benchmark POST takes the same snapshot/config, requires a pre-authored reference,
and saves the three run IDs plus individual failures. Failed/partial/mock results
and inconsistent returned model identities cannot become final-score eligible.
The benchmark manifest is captured even if a later method fails.

## Human annotation and operational metrics

```json
{
  "run_id": "run_<returned-id>",
  "annotator_id": "annotator-1",
  "segmentation_complete": true,
  "claims": [
    {"claim_id": "C01", "text": "Human-segmented atomic claim",
     "label": "Supported", "evidence_refs": ["view_<id>"],
     "numerical_correct": true, "scope_error": false}
  ],
  "expected_fact_coverage": {"EF01": true},
  "required_qualification_coverage": {},
  "question_relevance": 4,
  "scope_fidelity": true
}
```

Annotators segment the **whole summary**, not just the model's proposed claims.
`segmentation_complete=true` is a human attestation, not automatic validation of
segmentation. Every expected fact and qualification must receive a coverage label.
Claim IDs are unique within an annotation. Human evidence references can cite
independently inspected supporting analytical evidence.

Implemented candidate policies (explicitly versioned/frozen by the operator):

* Evaluable labels: `Supported`, `Contradicted`, `Unsupported`.
  `Not evaluable` is excluded from SCP/UCR/numerical denominators.
* SCP = Supported / evaluable claims.
* UCR = Unsupported / evaluable claims. Contradicted claims are reported separately;
  consequently UCR is not generally `1 - SCP`.
* IWC = sum(weight * correctly covered) / sum(weight), with positive preassigned
  weights and binary human coverage. Missing/incorrect facts both score zero.
* Numerical Correctness = human-correct / human-annotated numerical evaluable
  claims. The human numerical rubric covers value, sign, unit, period, scope and
  ordering; no lexical matching is presented as a numeric verifier.
* Qualification Coverage = satisfied / required qualifications.
* Relevance = human 1–4; Scope Fidelity = human binary.
* Empty denominators return **null**, not an inflated perfect score.

Annotations append revisions. Workspaces/reports select the latest annotation per
run/annotator, retaining full revision history. Pilot disagreement summaries align
identical claim text and expose segmentation mismatches; they are not a substitute
for a formal inter-annotator agreement study. Grouped reports separate protocol and
generation-config cohorts, average annotators/runs before scenario macro averaging,
and expose null handling. RQ3 still requires actual independent human judgments
and a justified statistical analysis; this implementation does not fabricate them.

## Error and integration behavior

422: invalid/unknown fields, unsupported grouping/tool arguments, invalid scope,
incomplete annotation. 409: frozen source/config/reference mutation, split conflict,
or HELD-OUT before freeze. 403/503: evaluator access/configuration. Provider errors
retain the existing sanitized 429/502/503/504 codes. Failed generation errors expose
`detail.run_id` so the operator/FE can retrieve the trace.

FE v2 should show `partial`/`failed` distinctly, selected B2 facts and B3 trace, and
use evaluator routes only in a trusted evaluation workspace. Six fixed KPI cards,
M1 controls, old snapshot nesting, and the previous annotation schema cannot be
used unchanged. The three-page FE now uses catalogue/prepare/generation. Historical
evaluation UI components and old API types are not used by this flow; independent
evaluator routes remain available through Swagger or trusted clients.
