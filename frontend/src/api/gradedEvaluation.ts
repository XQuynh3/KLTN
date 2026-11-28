/** Versioned P04 graded evaluator contract. This client never adapts legacy booleans. */
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'

export type P04Grade = 0 | 1 | 2 | 3
export type P04Metric = { numerator: number | null; denominator: number | null; value: number | null; status: string; reason?: string; n_valid?: number; n_na?: number; n_incomplete?: number; n_pending?: number }
export type P04ReferenceFact = {
  fact_id: string; statement: string; weight: number; weight_reason: string
  anchors: Record<'0' | '1' | '2' | '3', string>; evidence_refs: string[]
}
export type P04Reference = {
  protocol_version: 'P04-graded-v2'; reference_version: string; scenario_id: string; snapshot_id: string
  dataset_hash: string; question_id: string; citation_policy: 'none' | 'all_factual'
  expected_facts: P04ReferenceFact[]; required_qualifications: Array<{ qualification_id: string; requirement: string; applicable: boolean; trigger: string; reason: string; evidence_refs: string[] }>
  reference_status: 'PENDING' | 'FROZEN' | 'NOT_APPLICABLE'; split: 'DEV' | 'HELD-OUT'; provenance: Record<string, unknown>
}
export type P04Annotation = {
  protocol_version: 'P04-graded-v2'; reference_version: string; run_id: string; annotator_id: string
  annotation_mode: 'strict' | 'final'; annotation_status: 'complete' | 'incomplete'; segmentation_complete: boolean; claim_processing_complete: boolean
  claims: Array<Record<string, unknown>>
  ef_assessments: Record<string, { grade?: P04Grade | null; claim_ids: string[]; reason: string; provenance?: Record<string, unknown> }>
  qualification_assessments?: Record<string, { correct?: boolean; claim_ids?: string[]; reason?: string }>
  question_relevance?: 0 | 1 | 2 | 3 | null; clarity?: 0 | 1 | 2 | null
  concision?: Record<string, unknown> | null; style_preference?: Record<string, unknown> | null
  repetition_notes?: Array<Record<string, unknown>>; annotation_provenance?: Record<string, unknown>
}
export type P04SavedAnnotation = P04Annotation & {
  annotation_id: string; snapshot_id: string; scenario_id: string; method: string; dataset_hash: string
  reference_hash: string; run_status: string; score: { metrics: Record<string, P04Metric>; counts: Record<string, number>; [key: string]: unknown }
}
export type P04AutoProposal = {
  protocol_version: 'P04-graded-v2'; run_id: string; reference_version: string
  auto_evaluation_id: string; evaluator_version: string
  ef_proposals: Record<string, Record<string, unknown>>
  qualification_proposals: Record<string, Record<string, unknown>>
  provenance: Record<string, unknown>; status: 'proposed' | 'incomplete'
}

async function request<T>(path: string, evaluatorKey: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', 'X-Evaluator-Key': evaluatorKey, ...init?.headers },
  })
  if (!response.ok) {
    const body = await response.text()
    throw new Error(body || `Evaluation API returned ${response.status}`)
  }
  return response.json() as Promise<T>
}

export const saveP04Reference = (snapshotId: string, reference: P04Reference, evaluatorKey: string) =>
  request<P04Reference & { reference_hash: string }>(`/api/evaluations/graded/references/${encodeURIComponent(snapshotId)}`, evaluatorKey, { method: 'PUT', body: JSON.stringify(reference) })

export const getP04Reference = (snapshotId: string, referenceVersion: string, evaluatorKey: string) =>
  request<P04Reference & { reference_hash: string }>(`/api/evaluations/graded/references/${encodeURIComponent(snapshotId)}?reference_version=${encodeURIComponent(referenceVersion)}`, evaluatorKey)

export const saveP04Annotation = (annotation: P04Annotation, evaluatorKey: string) =>
  request<P04SavedAnnotation>('/api/evaluations/graded/annotations', evaluatorKey, { method: 'POST', body: JSON.stringify(annotation) })

export const saveP04HRR = (body: { run_id: string; annotator_id: string; rating: 1 | 2 | 3 | 4 | 5; source_output_hash: string; independent_rating: true }, evaluatorKey: string) =>
  request<{ hrr_id: string; rating: number }>('/api/evaluations/graded/hrr', evaluatorKey, { method: 'POST', body: JSON.stringify(body) })

export const getP04HRRContext = (runId: string, evaluatorKey: string) =>
  request<{ run_id: string; summary: string; source_output_hash: string; independent_rating_required: true }>(`/api/evaluations/graded/hrr-context/${encodeURIComponent(runId)}`, evaluatorKey)

export const getP04HRR = (hrrId: string, evaluatorKey: string) =>
  request<{ hrr_id: string; run_id: string; annotator_id: string; rating: number; independent_rating: true }>(`/api/evaluations/graded/hrr/${encodeURIComponent(hrrId)}`, evaluatorKey)

export const saveP04AutoProposal = (proposal: P04AutoProposal, evaluatorKey: string) =>
  request<P04AutoProposal & { proposal_id: string; scoring_status: 'NOT_SCORED_AUTO_PROPOSALS_ONLY' }>('/api/evaluations/graded/auto-proposals', evaluatorKey, { method: 'POST', body: JSON.stringify(proposal) })

export const getP04AutoProposal = (proposalId: string, evaluatorKey: string) =>
  request<P04AutoProposal & { proposal_id: string; scoring_status: string }>(`/api/evaluations/graded/auto-proposals/${encodeURIComponent(proposalId)}`, evaluatorKey)

export const getP04Annotation = (annotationId: string, evaluatorKey: string) =>
  request<P04SavedAnnotation>(`/api/evaluations/graded/annotations/${encodeURIComponent(annotationId)}`, evaluatorKey)

export const getP04Report = (evaluatorKey: string, split: 'DEV' | 'HELD-OUT' = 'DEV') =>
  request<{ split: string; by_scenario: unknown[] }>(`/api/evaluations/graded/reports/summary?split=${split}`, evaluatorKey)

export async function getP04ReportCsv(evaluatorKey: string, split: 'DEV' | 'HELD-OUT' = 'DEV') {
  const response = await fetch(`${API_BASE_URL}/api/evaluations/graded/reports/summary?split=${split}&format=csv`, {
    headers: { 'X-Evaluator-Key': evaluatorKey },
  })
  if (!response.ok) throw new Error((await response.text()) || `Evaluation API returned ${response.status}`)
  return response.text()
}
