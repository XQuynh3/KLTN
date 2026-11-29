const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? 'http://127.0.0.1:8000'

export type DatasetValidation = {
  row_count: number
  missing_values: Record<string, number>
  duplicate_rows: number
  type_issues: unknown[]
  rule_violations: Record<string, number>
}

export type UploadDatasetResponse = {
  dataset_id: string
  file_name: string
  status: string
  validation: DatasetValidation
}

export type StoredDataset = {
  dataset_id: string
  file_name: string
  status: string
  validation: DatasetValidation
  preprocessing?: {
    processed_row_count?: number
    canonical_columns?: string[]
    transformations?: string[]
  }
  metadata?: {
    dataset_start?: string | null
    dataset_end?: string | null
  }
  byte_size: number
}

export type Period = {
  start: string
  end: string
}

export type AnalyticsScope = {
  analysis_period: Period
  comparison_enabled: boolean
  comparison_period: Period | null
  filters: {
    country: string | null
    product: string | null
  }
}

export type ScenarioDefinition = {
  scenario_id: string
  target_refs: string[]
}

export type AnalyticsRequest = {
  dataset_id: string
  scope: AnalyticsScope
  scenario: ScenarioDefinition | null
}

export type BackendKpi = {
  id: 'KPI01' | 'KPI02' | 'KPI03' | 'KPI04' | 'KPI05' | 'KPI06'
  name: string
  value: number
  unit: string
  formula_id: string
}

export type BackendComparison = {
  comparison_id: string
  kpi_id: string
  current_value: number
  comparison_value: number
  absolute_change: number
  percentage_change: number | null
  direction: 'increase' | 'decrease' | 'unchanged'
  percentage_defined: boolean
}

export type BackendDerivedPattern = {
  pattern_id: string
  type: string
  statement: string
  supporting_refs: string[]
}

export type BackendReportingCondition = {
  condition_id: string
  type: string
  severity: 'info' | 'warning'
  applies_to: string[]
  message: string
  details: Record<string, unknown>
}

export type BackendDerivedContext = {
  context_id: string
  source_condition_ref: string
  type: string
  text: string
  verified: true
}

export type BackendEvidence = {
  evidence_id: string
  type: 'kpi' | 'comparison' | 'derived_pattern'
  supports_refs: string[]
  source_refs: string[]
  display_value: string | null
  description: string
}

export type AnalyticalSnapshot = {
  snapshot_id: string
  dataset_id: string
  schema_version: '1.0'
  scope: AnalyticsScope
  analytical_results: {
    kpis: BackendKpi[]
    comparisons: BackendComparison[]
    derived_patterns: BackendDerivedPattern[]
  }
  interpretation: {
    reporting_conditions: BackendReportingCondition[]
    context: {
      derived: BackendDerivedContext[]
      user_provided: unknown
    }
  }
  grounding: {
    evidence: BackendEvidence[]
  }
  evaluation_reference: unknown
  provenance: unknown
}

export type AnalyticsResponse = {
  snapshot_id: string
  analytical_snapshot: AnalyticalSnapshot
}

async function handleResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.text()
    throw new Error(`API ${response.status}: ${body}`)
  }

  return response.json() as Promise<T>
}

export async function uploadDataset(
  file: File,
): Promise<UploadDatasetResponse> {
  const formData = new FormData()
  formData.append('file', file)

  const response = await fetch(
    `${API_BASE_URL}/api/datasets/upload`,
    {
      method: 'POST',
      body: formData,
    },
  )

  return handleResponse<UploadDatasetResponse>(response)
}

export async function listStoredDatasets(): Promise<StoredDataset[]> {
  const response = await fetch(`${API_BASE_URL}/api/datasets`)
  const body = await handleResponse<{ datasets: StoredDataset[] }>(response)
  return body.datasets
}

export async function getStoredDataset(
  datasetId: string,
): Promise<StoredDataset> {
  const response = await fetch(
    `${API_BASE_URL}/api/datasets/${encodeURIComponent(datasetId)}`,
  )
  return handleResponse<StoredDataset>(response)
}

export async function runAnalytics(
  body: AnalyticsRequest,
): Promise<AnalyticsResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/analytics`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    },
  )

  return handleResponse<AnalyticsResponse>(response)
}

export type SummaryMethod = 'B1' | 'B2' | 'B3' | 'M1'

export type SummaryScope = {
  type: 'entire_analysis' | 'single_kpi'
  kpi_id: string | null
}

export type SummaryRequest = {
  snapshot_id: string
  method: SummaryMethod
  summary_scope: SummaryScope
  user_context: string | null
}

export type GenerationClaim = {
  text: string
  supporting_refs: string[]
}

export type SummaryResponse = {
  run_id: string
  snapshot_id: string
  method: SummaryMethod
  summary: string
  claims: GenerationClaim[]
  provider: string
  model: string
  prompt_version: string
}

export async function generateSummary(
  body: SummaryRequest,
): Promise<SummaryResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/summaries/generate`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    },
  )

  return handleResponse<SummaryResponse>(response)
}

export type BenchmarkMethodOutput = {
  run_id: string
  method: SummaryMethod
  summary: string
  claims: GenerationClaim[]
  provider: string
  model: string
  prompt_version: string
}

export type BenchmarkResponse = {
  benchmark_run_id: string
  snapshot_id: string
  runs: BenchmarkMethodOutput[]
  generation_config: Record<string, unknown>
  created_at: string
}

export type AnnotationTargetType =
  | 'expected_fact'
  | 'required_qualification'
  | 'claim'
  | 'traceability'

export type AnnotationTarget = {
  target_type: AnnotationTargetType
  target_id: string
  label: string
  note: string | null
}

export type AnnotationRequest = {
  benchmark_run_id: string
  method: SummaryMethod
  annotations: AnnotationTarget[]
}

export type AnnotationResponse = {
  status: string
  annotation_id: string
  count: number
}

export type ExpectedFact = {
  fact_id: string
  fact_type: string
  statement: string
  supporting_refs: string[]
  importance: string
}

export type RequiredQualification = {
  qualification_id: string
  trigger_condition_ref: string
  requirement_type: string
  requirement: string
  expected_interpretation: string
}

export type EvaluationReference = {
  expected_facts: ExpectedFact[]
  required_qualifications: RequiredQualification[]
  forbidden_claim_types: Array<{
    type: string
    description: string
  }>
}

export type SavedAnnotationRecord = {
  annotation_id: string
  benchmark_run_id: string
  snapshot_id: string
  method: SummaryMethod
  annotations: AnnotationTarget[]
  created_at: string
}

export type EvaluationWorkspaceResponse = {
  benchmark: BenchmarkResponse
  evaluation_reference: EvaluationReference
  annotations: SavedAnnotationRecord[]
  metrics: {
    status: string
    results: unknown
  }
}

export async function runBenchmark(
  snapshotId: string,
): Promise<BenchmarkResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/benchmarks/run`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        snapshot_id: snapshotId,
      }),
    },
  )

  return handleResponse<BenchmarkResponse>(response)
}

export async function saveEvaluationAnnotations(
  body: AnnotationRequest,
): Promise<AnnotationResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/evaluations/annotations`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    },
  )

  return handleResponse<AnnotationResponse>(response)
}

export async function getEvaluationWorkspace(
  benchmarkRunId: string,
): Promise<EvaluationWorkspaceResponse> {
  const response = await fetch(
    `${API_BASE_URL}/api/evaluations/${benchmarkRunId}`,
  )

  return handleResponse<EvaluationWorkspaceResponse>(response)
}
