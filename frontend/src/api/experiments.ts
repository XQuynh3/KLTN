const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'

export type BaselineMethod = 'B1' | 'B2' | 'B3'
export type QuestionType = 'overview' | 'trend' | 'comparison' | 'ranking' | 'mixed_signal' | 'data_quality'
export type FrozenScope = {
  analysis_period: { start: string; end: string }
  comparison_enabled: boolean
  comparison_period: { start: string; end: string } | null
  filters: { country: string | null; product: string | null }
  permitted_groupings: string[]
}
export type Scenario = {
  scenario_id: string; question_id: string; question: string; question_type: QuestionType; role_goal: string
  scope: FrozenScope | null
  preparation: { kpi_ids: string[]; group_by: string; version: string } | null
  preparable: boolean
  unavailable_reason?: string
}
export type Catalogue = { catalogue_version: string; catalogue_hash: string; scenarios: Scenario[] }
export type Snapshot = {
  identity: { snapshot_id: string; dataset_id: string; scenario_id: string; question_id: string }
  generation_scenario: { question: string; question_type: QuestionType }
  frozen_scope: FrozenScope
  queryable_views: AnalyticalView[]
}
export type ExperimentContext = {
  datasetId: string; snapshotId: string; scenarioId: string; questionId: string; question: string; questionType: QuestionType
  start: string; end: string; comparisonStart?: string; comparisonEnd?: string; country: string; product: string
  referenceReadiness?: { status: 'ready' | 'blocked'; reason: string; reference_version?: string; differences?: Record<string, unknown> }
}
export type Fact = { fact_id: string; category: string; text: string; supporting_refs: string[]; relevance_score: number }
export type AnalyticalView = { view_ref: string; group_by: string; kpi_ids: string[]; rows: Record<string, unknown>[] }
export type OperationStep = {
  step: number
  action?: { tool: 'filter_scope' | 'aggregate_kpi' | 'compare_periods' | 'rank_table' | 'finish'; arguments: Record<string, unknown> }
  result?: Record<string, unknown>
  status: string
  error_code?: string
}
export type BaselineRun = {
  run_id: string; snapshot_id: string; scenario_id: string; question_id: string; method: BaselineMethod
  summary?: string; status: 'completed' | 'partial' | 'failed'; finish_reason: string
  provider?: string; model?: string; is_mock: boolean
  candidate_fact_count: number; selected_facts: Fact[]; operation_count: number; planner_step_count: number
  operation_trace: OperationStep[]
  generation_input?: { tables: AnalyticalView[]; question: string }
}
export type BaselineResult = { run?: BaselineRun; error?: string; loading?: boolean }
export type BaselineResults = Partial<Record<BaselineMethod, BaselineResult>>

export class ExperimentApiError extends Error {
  status: number
  runId?: string
  constructor(status: number, message: string, runId?: string) {
    super(message)
    this.status = status
    this.runId = runId
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, init)
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null)
    const detail = payload && typeof payload === 'object' && 'detail' in payload ? payload.detail : null
    const code = detail && typeof detail === 'object' && 'code' in detail ? String(detail.code) : `HTTP_${response.status}`
    const message = code === 'LLM_RATE_LIMITED'
      ? 'Provider rate limit reached. Wait before retrying this baseline.'
      : code === 'INVALID_MODEL_REFERENCES'
        ? 'The generated response cited evidence outside the prepared inputs.'
      : detail && typeof detail === 'object' && 'message' in detail ? String(detail.message) : 'Request failed. Check the experiment and backend configuration.'
    const runId = detail && typeof detail === 'object' && 'run_id' in detail ? String(detail.run_id) : undefined
    throw new ExperimentApiError(response.status, `${code}: ${message}`, runId)
  }
  return response.json() as Promise<T>
}

export const getScenarios = (signal?: AbortSignal) => request<Catalogue>('/api/scenarios', { signal })
export const getSnapshot = (id: string, signal?: AbortSignal) => request<Snapshot>(`/api/snapshots/${encodeURIComponent(id)}`, { signal })
export const getBaselineRun = (id: string, signal?: AbortSignal) => request<BaselineRun>(`/api/summaries/runs/${encodeURIComponent(id)}`, { signal })
export const prepareExperiment = (datasetId: string, scenarioId: string, catalogueHash: string, signal?: AbortSignal) => request<{ snapshot_id: string; analytical_snapshot: Snapshot; reference_readiness: NonNullable<ExperimentContext['referenceReadiness']> }>('/api/experiments/prepare', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, signal,
  body: JSON.stringify({ dataset_id: datasetId, scenario_id: scenarioId, catalogue_hash: catalogueHash, evaluation_mode: true }),
})
const pendingBaselines = new Map<string, Promise<BaselineRun>>()
const baselineKey = (snapshotId: string, method: BaselineMethod) => `${snapshotId}:${method}`
export const isBaselinePending = (snapshotId: string, method: BaselineMethod) => pendingBaselines.has(baselineKey(snapshotId, method))
export const isAnyBaselinePending = () => pendingBaselines.size > 0
export const releaseBaseline = (snapshotId: string, method: BaselineMethod) => { pendingBaselines.delete(baselineKey(snapshotId, method)) }
export const generateBaseline = (snapshotId: string, method: BaselineMethod): Promise<BaselineRun> => {
  const key = baselineKey(snapshotId, method)
  const existing = pendingBaselines.get(key)
  if (existing) return existing
  // No abort signal or client timeout: paced B3 runs may take several minutes.
  const pending = request<BaselineRun>('/api/summaries/generate', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ snapshot_id: snapshotId, method }),
  })
  pendingBaselines.set(key, pending)
  return pending
}

export function experimentContext(snapshot: Snapshot, referenceReadiness?: ExperimentContext['referenceReadiness']): ExperimentContext {
  const scope = snapshot.frozen_scope
  return {
    datasetId: snapshot.identity.dataset_id, snapshotId: snapshot.identity.snapshot_id,
    scenarioId: snapshot.identity.scenario_id, questionId: snapshot.identity.question_id,
    question: snapshot.generation_scenario.question, questionType: snapshot.generation_scenario.question_type,
    start: scope.analysis_period.start, end: scope.analysis_period.end,
    ...(scope.comparison_enabled && scope.comparison_period ? { comparisonStart: scope.comparison_period.start, comparisonEnd: scope.comparison_period.end } : {}),
    country: scope.filters.country ?? '', product: scope.filters.product ?? '', referenceReadiness,
  }
}
