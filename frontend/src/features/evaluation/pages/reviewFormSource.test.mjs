import test from 'node:test'
import assert from 'node:assert/strict'
import { chooseAssistedFormSource } from './reviewFormSource.ts'
import { formFromSaved } from './reviewFormState.ts'

const identity = {
  run_id: 'run_b2b96331ddab43f8', annotator_id: 'Quynh',
  reference_version: 'retail-ii-S04-membership-v3-3fad41dc',
  snapshot_hash: 'snapshot-hash', output_hash: 'output-hash', reference_hash: 'reference-hash',
}
const draft = overrides => ({ ...identity, draft_id: 'draft-1', completion_mode: 'assisted_after_auto',
  revision: 1, created_at: '2026-11-23T15:50:34.962102+00:00', updated_at: '2026-11-23T15:50:43.527485+00:00',
  annotation: { claims: [] }, ...overrides })
const submission = overrides => ({ ...identity, annotation_id: 'annotation-2', revision: 1,
  submitted_at: '2026-11-24T06:49:33.611797+00:00', claims: claimRows(), ...overrides })
const claimRows = () => Array.from({ length: 9 }, (_, i) => ({ claim_id: `HC${String(i + 1).padStart(3, '0')}` }))
const restore = (draftValue, submittedValue) => {
  const source = chooseAssistedFormSource(identity, draftValue, submittedValue)
  const annotation = source === 'draft' ? draftValue?.annotation : source === 'submission' ? submittedValue : null
  const form = annotation ? formFromSaved({ reference: { expected_facts: [], required_qualifications: [] } }, annotation) : null
  return { source, form }
}

test('new submission wins over an old empty Assisted draft even when draft is the latest draft revision', () => {
  const loaded = restore(draft(), submission({ annotation_id: 'annotation-2' }))
  assert.equal(loaded.source, 'submission')
  assert.deepEqual(loaded.form.claims.map(c => c.claim_id), claimRows().map(c => c.claim_id))
})

test('new in-progress Assisted draft wins over an older submission regardless of separate revision counters', () => {
  const inProgress = draft({ draft_id: 'recovery-b1', revision: 2, updated_at: '2026-11-24T08:00:00+00:00',
    annotation: { claims: claimRows() } })
  const loaded = restore(inProgress, submission({ revision: 5 }))
  assert.equal(loaded.source, 'draft')
  assert.deepEqual(loaded.form.claims.map(c => c.claim_id), claimRows().map(c => c.claim_id))
})

test('after submitting and reopening, the newer submitted annotation wins over its pre-submit draft', () => {
  const preSubmitDraft = draft({ draft_id: 'draft-revision', revision_of_annotation_id: 'annotation-1',
    annotation: { revision_of_annotation_id: 'annotation-1', claims: [{ claim_id: 'HC001' }] } })
  const submitted = submission({ annotation_id: 'annotation-2', revision_of_annotation_id: 'annotation-1',
    submitted_at: '2026-11-24T06:00:00+00:00' })
  const loaded = restore(preSubmitDraft, submitted)
  assert.equal(loaded.source, 'submission')
  assert.deepEqual(loaded.form.claims.map(c => c.claim_id), claimRows().map(c => c.claim_id))
})

test('a candidate with a different output identity is ignored', () => {
  assert.equal(restore(draft({ output_hash: 'other-output' }), submission()).source, 'submission')
})
