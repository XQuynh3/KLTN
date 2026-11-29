export const REVIEW_CONTRACT_VERSION = 'p04-human-review-workspace-v1' as const
export type ReviewMetric = {
  name?: string; formula?: string; scale?: string; source?: string
  value: number | null; numerator: number | null; denominator: number | null
  status: string; reason?: string; missing_fact_ids?: string[]; unassessable_count?: number
  provenance?: Record<string, unknown>
}
export type ReviewClaim = {
  claim_id: string; text: string; start: number; end: number; notes?: string
  classification: 'S' | 'U' | 'C' | null; factual_status?: 'factual' | 'nonfactual' | 'context_only' | 'duplicate'
  canonical_claim_id?: string | null; exclusion_reason?: string; reason?: string
  quantitative: boolean | null; numerical_status: 'correct' | 'incorrect' | 'unverifiable' | 'unassessed' | null
  scope_status: 'IN' | 'OUT' | 'UNASSESSABLE' | null
  citation_review_status: 'assessed' | 'unassessed'; citation_checks: Array<{ citation_id: string; supports_claim: boolean }>
  citations: string[]
  evidence_refs?: string[]
  assisted_provenance?: { accepted: true; label_source: 'auto' | 'human_added' | 'human_corrected'; parent_proposal_id: string | null; reviewer_id: string; review_reason: string }
}
export type ReviewEFAssessment = {
  grade: 0 | 1 | 2 | 3 | null; claim_ids: string[]; reason: string; notes: string
  status: 'complete' | 'incomplete'; provenance: Record<string, unknown>
  supporting_spans: Array<{ start: number; end: number; text: string }>
  unresolved_issues: string[]; omission_confirmed: boolean | null
}
export type ReviewAnnotation = {
  protocol_version: 'P04-graded-v2'; workspace_contract_version: typeof REVIEW_CONTRACT_VERSION
  reference_version: string; run_id: string; annotator_id: string; annotation_mode: 'strict' | 'final'
  annotation_status: 'complete' | 'incomplete'; segmentation_complete: boolean; claim_processing_complete: boolean
  claims: ReviewClaim[]; excluded_claims: ReviewClaim[]; ef_assessments: Record<string, ReviewEFAssessment>
  qualification_assessments: Record<string, { correct: boolean | null; claim_ids: string[]; reason: string; notes: string }>
  question_relevance: 0 | 1 | 2 | 3 | null; clarity: 0 | 1 | 2 | null
  concision: Record<string, unknown> | null; style_preference: Record<string, unknown> | null
  repetition_notes: Array<Record<string, unknown>>; annotation_provenance: Record<string, unknown>
  unresolved_issues: string[]; source_summary: string; notes: Record<string, string>
  revision_of_annotation_id?: string | null; revision_reason?: string | null
  annotation_id?: string; revision?: number; submitted_at?: string; created_at?: string
  snapshot_hash?: string; output_hash?: string; reference_hash?: string
}
export type ReviewCaseRow = {
  case_id: string; run_id: string; snapshot_id: string; scenario_id: string; question_id: string; question: string
  scope: { analysis_period: { start: string; end: string }; comparison_enabled: boolean; comparison_period: { start: string; end: string } | null; filters: { country: string | null; product: string | null } }
  split: 'DEV' | 'HELD-OUT' | null; method: string; provider: string | null; model: string | null
  run_status: string; run_error: string | null; run_diagnostics?: unknown; created_at: string; reference_version: string; reference_hash: string
  discovery_status: 'selectable' | 'blocked'; blocked_reason: string | null
  auto_status: string; auto_evaluation_id: string | null; auto_blocked_reason?: string | null; human_status: string; revision: number | null
}
export type ReviewAutoReport = {
  evaluation_id?: string; status?: string; execution_status?: string; auto_judgment_log?: { prompt_version?: string }
  score?: { metrics?: Record<string, ReviewMetric> }
  score_detail?: { expected_facts?: Array<{ fact_id: string; grade: number|null; status: string; reason?: string; numerator: number|null; denominator: number|null }> }
  [key: string]: unknown
}
export type ReviewCase = ReviewCaseRow & {
  contract_version: typeof REVIEW_CONTRACT_VERSION; protocol_version: 'P04-graded-v2'
  completion_mode?: 'assisted_after_auto' | 'independent'; hrr_status?: string; hrr_record?: { rating: number } | null
  run_diagnostics?: unknown; output: string; output_hash: string; generator_claims: Array<{ text: string; supporting_refs?: string[] }>
  references_attached_by_generator: string[]; generation_trace: Record<string, unknown> | null
  snapshot_hash: string; hrr_required: boolean; hrr_saved: boolean; hrr_gate?: string
  human_annotation_mode?: 'strict' | 'final' | null; latest_strict_annotation_id?: string | null
  human_annotation_id?: string | null; partition?: string
  human_annotation_status?: 'complete' | 'incomplete' | null
  human_score?: { metrics: Record<string, ReviewMetric> } | null
  human_score_detail?: { expected_facts?: Array<{ fact_id: string; grade: number|null; status: string; reason: string; numerator: number|null; denominator: number|null; missing_inputs: string[] }> } | null
  reference: { expected_facts: Array<{ fact_id: string; statement: string; weight: number; weight_reason: string; anchors: Record<'0'|'1'|'2'|'3', string>; allowed_grades?: number[]; evidence_refs: string[] }>; required_qualifications: Array<{ qualification_id: string; requirement: string; applicable: boolean; trigger: string; reason: string; evidence_refs: string[] }>; citation_policy: string; reference_status: string; reference_version: string; reference_hash: string; provenance: Record<string, unknown> } | null
  evidence: Array<{ evidence_id: string; value: unknown }>; auto: ReviewAutoReport | null
}
export type ReviewComparison = { contract_version: string; run_id: string; valid_pair: boolean; reason?: string
  claim_alignment_policy_version?: string
  ef_comparison: Array<{ fact_id: string; auto_grade: number|null; auto_status: string; auto_reason?: string; human_grade: number|null; human_status: string; human_reason?: string; difference: number|null; comparison_status?: string; notes?: string }>
  claim_alignment: Array<{ human_claim_id: string; text: string; start?: number|null; end?: number|null; human_span?: { start: number|null; end: number|null }|null; normalized_source_span?: { start: number|null; end: number|null }|null; auto_candidate_ids: string[]; auto_candidate_spans?: Array<{ claim_id: string|null; start: number|null; end: number|null; text: string|null }>; match_type?: 'exact'|'boundary_normalized'|null; status: string; alignment_reason?: string; human_classification?: string|null; auto_classification?: string|null; notes?: string }>
  metric_comparison: Record<string, { auto: ReviewMetric; human: ReviewMetric; difference: number | null; status: string; reason?: string }> }

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'

function formatApiErrorDetail(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object') {
    const record = detail as Record<string, unknown>
    if (typeof record.message === 'string' && record.message.trim()) {
      const extras = [
        Array.isArray(record.duplicate_claim_ids) && record.duplicate_claim_ids.length
          ? `duplicates: ${record.duplicate_claim_ids.join(', ')}`
          : null,
        Array.isArray(record.blank_claim_indexes) && record.blank_claim_indexes.length
          ? `blank indexes: ${record.blank_claim_indexes.join(', ')}`
          : null,
        typeof record.code === 'string' ? record.code : null,
      ].filter(Boolean)
      return extras.length ? `${record.message} (${extras.join('; ')})` : record.message
    }
    return JSON.stringify(detail)
  }
  return fallback
}

async function request<T>(path: string, key: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}/api/evaluations${path}`, {
    ...init, headers: { 'Content-Type': 'application/json', 'X-Evaluator-Key': key, ...init?.headers },
  })
  if (!response.ok) {
    let message = response.status === 524
      ? 'Evaluation API timed out through the tunnel (HTTP 524). Retry; long Auto/generation work should use job polling.'
      : `Evaluation API returned ${response.status}`
    try {
      const body = await response.json() as { detail?: unknown }
      message = formatApiErrorDetail(body.detail ?? body, message)
    } catch { /* keep HTTP status / 524 guidance */ }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

async function requestJsonBlob(path: string, key: string): Promise<Blob> {
  const response = await fetch(`${API_BASE_URL}/api/evaluations${path}`, {
    headers: { 'X-Evaluator-Key': key },
  })
  if (!response.ok) {
    let message = `Evaluation API returned ${response.status}`
    try {
      const body = await response.json() as { detail?: unknown }
      message = formatApiErrorDetail(body.detail ?? body, message)
    } catch { /* keep HTTP status */ }
    throw new Error(message)
  }
  return response.blob()
}

export const getReviewCases = (key: string, annotatorId: string) =>
  request<{ contract_version: string; cases: ReviewCaseRow[] }>(`/graded/workspace/cases?annotator_id=${encodeURIComponent(annotatorId)}`, key)
export const getReviewCase = (key: string, runId: string, annotatorId: string) =>
  request<ReviewCase>(`/graded/workspace/cases/${encodeURIComponent(runId)}?annotator_id=${encodeURIComponent(annotatorId)}`, key)
export const revealAssistedAuto = (key: string, runId: string, annotatorId: string, referenceVersion: string, attestationReason: string) =>
  request<Record<string, unknown>>('/graded/workspace/assisted/reveal-auto', key, { method: 'POST', body: JSON.stringify({ run_id: runId, annotator_id: annotatorId, reference_version: referenceVersion, reviewer_confirmed_auto_view: true, attestation_reason: attestationReason }) })
export const getAssistedReviewCase = (key: string, runId: string, annotatorId: string, referenceVersion: string) =>
  request<ReviewCase>(`/graded/workspace/assisted/cases/${encodeURIComponent(runId)}?annotator_id=${encodeURIComponent(annotatorId)}&reference_version=${encodeURIComponent(referenceVersion)}`, key)
export const getReviewHrr = (key: string, runId: string, annotatorId: string) =>
  request<{ hrr: { rating: number } | null }>(`/graded/workspace/hrr/${encodeURIComponent(runId)}/${encodeURIComponent(annotatorId)}`, key)
export const saveReviewHrr = (key: string, value: { run_id: string; annotator_id: string; rating: 1|2|3|4|5; source_output_hash: string; independent_rating: true }) =>
  request<{ hrr_id: string }>('/graded/hrr', key, { method: 'POST', body: JSON.stringify(value) })
export const saveReviewDraft = (key: string, value: Record<string, unknown>) =>
  request<{ draft_id: string; revision: number }>('/graded/workspace/drafts', key, { method: 'PUT', body: JSON.stringify(value) })
export const getReviewDraft = (key: string, runId: string, annotatorId: string, referenceVersion?: string) =>
  request<{ draft: ({ draft_id: string; run_id: string; annotator_id: string; reference_version: string
    snapshot_hash: string; output_hash: string; reference_hash: string; revision?: number
    revision_of_annotation_id?: string | null; completion_mode?: string; created_at?: string; updated_at?: string
    annotation: Partial<ReviewAnnotation> } & Record<string, unknown>) | null }>(`/graded/workspace/drafts/${encodeURIComponent(runId)}/${encodeURIComponent(annotatorId)}${referenceVersion ? `?reference_version=${encodeURIComponent(referenceVersion)}` : ''}`, key)
export const getReviewSubmission = (key: string, annotationId: string) =>
  request<ReviewAnnotation>(`/graded/annotations/${encodeURIComponent(annotationId)}`, key)
export const submitReview = (key: string, value: ReviewAnnotation) =>
  request<Record<string, unknown>>('/graded/workspace/submit', key, { method: 'POST', body: JSON.stringify(value) })
export const revealAuto = (key: string, runId: string, annotatorId: string) =>
  request<{ exposure_id: string; run_id: string; annotator_id: string; annotation_id: string }>('/graded/workspace/reveal-auto', key, { method: 'POST', body: JSON.stringify({ run_id: runId, annotator_id: annotatorId }) })
export const startAutoEvaluation = (key: string, runId: string, retry = false) =>
  request<{ job_id: string; run_id: string; status: string; blocked_reason?: string | null; evaluation_id?: string }>('/graded/workspace/auto/start', key, { method: 'POST', body: JSON.stringify({ run_id: runId, retry }) })
export const getAutoEvaluationJob = (key: string, jobId: string) =>
  request<{ job_id: string; run_id: string; status: string; blocked_reason?: string | null; evaluation_id?: string | null; error_type?: string | null }>(`/graded/workspace/auto/jobs/${encodeURIComponent(jobId)}`, key)
export const getReviewComparison = (key: string, runId: string, annotatorId: string) =>
  request<ReviewComparison>(`/graded/workspace/comparison/${encodeURIComponent(runId)}/${encodeURIComponent(annotatorId)}`, key)
export const exportReviewBundle = (key: string, runId: string, annotatorId: string) =>
  requestJsonBlob(`/graded/workspace/bundles/${encodeURIComponent(runId)}?annotator_id=${encodeURIComponent(annotatorId)}`, key)
export const exportAllReviewBundles = (key: string, annotatorId: string) => requestJsonBlob(`/graded/workspace/bundles?annotator_id=${encodeURIComponent(annotatorId)}`, key)
export const importReviewBundle = (key: string, rawJson: string) =>
  request<Record<string, unknown>>('/graded/workspace/bundles/import', key, { method: 'POST', body: rawJson })
export const exportReviewData = (key: string, kind: 'annotations'|'scores'|'comparisons', annotatorId?: string) =>
  request<Record<string, unknown>>(`/graded/workspace/exports/${kind}${annotatorId ? `?annotator_id=${encodeURIComponent(annotatorId)}` : ''}`, key)
