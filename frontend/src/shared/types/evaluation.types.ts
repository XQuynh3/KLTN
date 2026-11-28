export const evaluationMetrics = ['Numerical Correctness', 'Claim Correctness', 'Unsupported Claim Rate', 'Information Coverage', 'Qualification Coverage', 'Traceability Accuracy'] as const

import type { AnalyticalEvidence } from './analytics.types'
import type { GenerationMode } from './generation.types'

export type EvaluationMetric = typeof evaluationMetrics[number]
export type EvaluationMetricState =
  | { metric: EvaluationMetric; status: 'pending'; value: null }
  | { metric: EvaluationMetric; status: 'unavailable'; value: null; reason: string }

// This prototype contract deliberately has no scored state yet.
export type EvaluationRun = {
  id: string
  summaryRunId: string
  evidenceId: string
  reportId: string
  scenarioId?: string
  status: 'pending'
  metrics: EvaluationMetricState[]
}


export type GeneratorConfiguration = { model: string | null; promptVersion: string | null }

export type EvaluatorConfiguration = {
  deterministicChecks: 'planned'
  humanRubric: 'planned'
  llmJudge: { optional: true; model: string | null; promptVersion: string | null }
}

export type BenchmarkMethodRun = {
  method: GenerationMode
  evidenceId: string
  reportId: string
  input: {
    kpiTable?: AnalyticalEvidence['kpiResults']
    structuredEvidence?: { kpis: AnalyticalEvidence['kpiResults']; records: AnalyticalEvidence['evidenceItems'] }
    context?: Pick<AnalyticalEvidence, 'datasetName' | 'scope' | 'supportingContext' | 'requiredQualifications'>
  }
  outputStatus: 'not-generated' | 'generated'
  generator: GeneratorConfiguration
  generatedText: string | null
  metrics: EvaluationMetricState[]
}

export type BenchmarkRun = {
  benchmarkRunId: string
  // One fixed input for all methods; per-method entries reference its ID.
  evidence: AnalyticalEvidence
  runs: { [Mode in GenerationMode]: BenchmarkMethodRun & { method: Mode } }
  generator: GeneratorConfiguration
  evaluator: EvaluatorConfiguration
  status: 'prepared'
}


export type ClaimLabel = 'Supported' | 'Incorrect' | 'Unsupported' | 'Not verifiable'
export const unsupportedClaimCategories = ['Causal explanation', 'Prediction', 'Profitability / cost claim', 'Customer motivation', 'Scope overgeneralization', 'Other'] as const
export type UnsupportedClaimCategory = typeof unsupportedClaimCategories[number]

export type ClaimAnnotation = {
  claimId: string
  text: string
  label: ClaimLabel | null
  comment: string
  unsupportedCategories: UnsupportedClaimCategory[]
  unsupportedComment: string
}
export type QualificationAnnotation = { id: string; text: string; label: 'Present and correct' | 'Missing' | 'Incorrect / misleading' | null }
export type ExpectedFactAnnotation = { id: string; text: string; label: 'Present and correct' | 'Missing' | 'Incorrect' | null }
export type TraceabilityAnnotation = { evidenceId: string; claimId: string; label: 'Supports claim' | 'Does not support claim' | 'Cannot determine' | null }

export type HumanAnnotation = {
  benchmarkRunId: string
  method: GenerationMode
  status: 'draft' | 'saved'
  claims: ClaimAnnotation[]
  qualifications: QualificationAnnotation[]
  expectedFacts: ExpectedFactAnnotation[]
  traceability: TraceabilityAnnotation[]
  reviewerComment: string
}
