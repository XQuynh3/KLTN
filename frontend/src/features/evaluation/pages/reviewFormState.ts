import type { ReviewAnnotation, ReviewCase, ReviewClaim, ReviewEFAssessment } from '../../../api/reviewWorkspace'

export type ClaimDraft = ReviewClaim
export type FormState = {
  claims: ClaimDraft[]; ef: Record<string, ReviewEFAssessment>
  qualifications: ReviewAnnotation['qualification_assessments']; runNote: string
  qr: ReviewAnnotation['question_relevance']; clarity: ReviewAnnotation['clarity']
  concision: string; style: string; segmentation: boolean; processing: boolean
  mode: 'strict' | 'final'; remaining: string; reassessmentReason: string; revisionReason: string
  retractedClaimIds: string[]
}

export const blankForm = (): FormState => ({ claims: [], ef: {}, qualifications: {}, runNote: '', qr: null, clarity: null,
  concision: '', style: '', segmentation: false, processing: false, mode: 'strict', remaining: '', reassessmentReason: '', revisionReason: '', retractedClaimIds: [] })

export function createEmptyForm(reviewCase: ReviewCase): FormState {
  const form = blankForm()
  form.ef = Object.fromEntries((reviewCase.reference?.expected_facts ?? []).map(f => [f.fact_id, {
    grade: null, claim_ids: [], reason: '', notes: '', status: 'incomplete' as const, provenance: { source: 'human' },
    supporting_spans: [], unresolved_issues: ['human_assessment_pending'], omission_confirmed: null,
  } as ReviewEFAssessment]))
  form.qualifications = Object.fromEntries((reviewCase.reference?.required_qualifications ?? []).filter(q => q.applicable).map(q => [q.qualification_id, { correct: null, claim_ids: [], reason: '', notes: '' }]))
  return form
}

export function formFromSaved(c: ReviewCase, value: Partial<ReviewAnnotation>): FormState {
  const initial = createEmptyForm(c)
  const claimRows = [...(value.claims ?? []), ...(value.excluded_claims ?? [])] as ClaimDraft[]
  return { ...initial, claims: claimRows, ef: { ...initial.ef, ...(value.ef_assessments ?? {}) },
    qualifications: { ...initial.qualifications, ...(value.qualification_assessments ?? {}) },
    runNote: value.notes?.run ?? '', qr: value.question_relevance ?? null, clarity: value.clarity ?? null,
    concision: String(value.concision?.notes ?? ''), style: String(value.style_preference?.notes ?? ''),
    segmentation: value.segmentation_complete ?? false, processing: value.claim_processing_complete ?? false,
    mode: value.annotation_mode ?? 'strict', remaining: String(value.annotation_provenance?.remaining_summary ?? ''),
    reassessmentReason: String(value.annotation_provenance?.reassessment_reason ?? ''), revisionReason: '',
    retractedClaimIds: (value.annotation_provenance?.retracted_claim_ids as string[] | undefined) ?? [] }
}
