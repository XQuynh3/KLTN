export type ReviewFormIdentity = {
  run_id: string
  annotator_id: string
  reference_version: string
  snapshot_hash: string
  output_hash: string
  reference_hash: string
}

type DraftCandidate = ReviewFormIdentity & {
  draft_id: string
  completion_mode?: string
  revision_of_annotation_id?: string | null
  created_at?: string
  updated_at?: string
  annotation?: { revision_of_annotation_id?: string | null }
}

type SubmissionCandidate = ReviewFormIdentity & {
  annotation_id: string
  submitted_at?: string
  created_at?: string
}

function matchesIdentity(candidate: ReviewFormIdentity | undefined, identity: ReviewFormIdentity) {
  return Boolean(candidate && candidate.run_id === identity.run_id && candidate.annotator_id === identity.annotator_id
    && candidate.reference_version === identity.reference_version && candidate.snapshot_hash === identity.snapshot_hash
    && candidate.output_hash === identity.output_hash && candidate.reference_hash === identity.reference_hash)
}

function timestamp(value?: string) {
  if (!value) return null
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : null
}

/** Pick the newest valid form state. Draft and submission revision counters are separate histories. */
export function chooseAssistedFormSource(
  identity: ReviewFormIdentity,
  draft?: DraftCandidate | null,
  submission?: SubmissionCandidate | null,
): 'draft' | 'submission' | 'empty' {
  const validDraft = Boolean(draft && draft.completion_mode === 'assisted_after_auto' && matchesIdentity(draft, identity))
  const validSubmission = Boolean(submission && matchesIdentity(submission, identity))
  if (validDraft && !validSubmission) return 'draft'
  if (validSubmission && !validDraft) return 'submission'
  if (!validDraft && !validSubmission) return 'empty'

  const draftTime = timestamp(draft?.updated_at) ?? timestamp(draft?.created_at)
  const submissionTime = timestamp(submission?.submitted_at) ?? timestamp(submission?.created_at)
  const basedOnSubmission = draft?.revision_of_annotation_id === submission?.annotation_id
    || draft?.annotation?.revision_of_annotation_id === submission?.annotation_id

  if (draftTime !== null && submissionTime !== null) {
    if (draftTime > submissionTime) return 'draft'
    if (draftTime < submissionTime) return 'submission'
    return basedOnSubmission ? 'draft' : 'submission'
  }
  if (basedOnSubmission) return 'draft'
  return 'submission'
}
