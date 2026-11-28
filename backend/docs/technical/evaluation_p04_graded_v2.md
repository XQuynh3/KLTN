# Evaluation contract migration: P04-graded-v2

## Supplied artifacts and parity

The supplied full instruction file is `Yeu_cau_dong_bo_backend_P04_IWC_GC(1).md`; its target contract is P04-graded-v2. The current generation catalogue is `scenario-catalogue-v3-pilot-2`. The workspace did not contain `P04_framework_metrics.md`, P04 JSON templates, `fixture_expected.json`, or the canonical `backend/scripts/score_evaluation.py`. The three ZIPs in the workspace also contain none of these. The local API and CLI share `app.v2.graded_evaluation.score_evaluation`; parity with the unavailable canonical script is unverified.

## Version boundary and migration

The existing `/api/evaluations/references`, `/api/evaluations/annotations`, `/api/evaluations/reports/summary`, and workspace routes remain pilot-v1 binary protocol. Existing stored records remain in `evaluation_references_v2` and `annotations_v2`; they are never converted to graded scores.

P04 uses separate routes and storage:

1. Prepare a snapshot from the live scenario catalogue and author a reference before generating output.
2. `PUT /api/evaluations/graded/references/{snapshot_id}` stores a versioned P04 reference. It checks snapshot, scenario, question and dataset hash. References lock after generation. Generation is blocked while a P04 reference is PENDING. A one-way PENDING-to-FROZEN transition is permitted before output generation and without changing research content. A new reference version requires a new snapshot.
3. `GET /api/evaluations/graded/hrr-context/{run_id}` returns the output and its source hash without reading a reference. Record the independent reader's 1–5 rating with `POST /api/evaluations/graded/hrr` before reference-based annotation. The rating has no reference payload and cannot be overwritten.
4. `POST /api/evaluations/graded/annotations` stores an append-only human annotation. Strict and final are separate modes. Final annotations require a source strict annotation, explicit retracted claim IDs, the remaining text, and reassessment provenance. Full grade is rejected for a strict claim marked conflicting with the reference.
5. `GET /api/evaluations/graded/annotations/{id}`, `GET /api/evaluations/graded/annotations?format=json|csv`, and `GET /api/evaluations/graded/reports/summary?split=DEV|HELD-OUT&format=json|csv` expose stored scores and aggregation. JSON/CSV retain protocol/reference/dataset/config IDs, numerator, denominator, value, status and valid/N/A/unassessable/incomplete/pending counts. Failed/partial/empty executions and unannotated runs are reported separately.

All evaluator routes require `X-Evaluator-Key`. Do not put this secret in browser code. `frontend/src/api/gradedEvaluation.ts` defines the versioned client contract; an authenticated server-side adapter should supply the key. The existing prototype binary evaluator remains on its old API and is not silently migrated.

CLI scoring reads a JSON object with `reference` and `annotation`:

```powershell
cd backend
python -m app.v2.graded_cli docs/technical/p04_graded_v2_example.json
```

The checked-in example is explicitly a draft schema fixture, not a frozen reference, pilot result, or human rating. Change the reference to `FROZEN` only after the research team freezes the EF/weight/anchor/qualification decisions. The CLI invokes the same score core as the API.

## Supported calculations and limits

GC/IWC use the same integer EF grades, preserve unreduced numerator/denominator and do not calculate over missing EFs. Invalid reference weights, IDs, anchors, and grades fail validation. N/A requires an explicitly empty `NOT_APPLICABLE` EF reference. SCP/UCR/CR, NC, QR, SF, ECR/EPR, QC, and Clarity follow the supplied metric rules when the human annotation contains the required decisions; missing work remains incomplete/pending. Unverifiable numerical claims stay in the NC denominator. HRR is independent and separate; concision/style/repetition inputs remain separate from factual metrics.

The canonical P04 templates/scorer were unavailable, so parity with that scorer remains unverified. The separate Auto pipeline in `app.v2.auto_evaluation` now runs reference-blind claim extraction and verification, then a versioned semantic EF/claim/QL judgment stage against an exact frozen P04 reference. Auto and human assessments remain separate; the shared scorer accepts `source=auto` only through an explicit Auto allowlist. Auto accuracy is not validated against humans. HRR and style preference remain human-only/pending. See `auto_p04_pipeline.md` for API, CLI, cache and configuration details. Detailed rubric decisions absent from the supplied request, frozen references and real-output pilot results remain pending.
