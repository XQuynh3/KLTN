import type { AnalyticalEvidence } from '../../shared/types/analytics.types'
import { evaluationMetrics, type BenchmarkRun, type EvaluatorConfiguration } from '../../shared/types/evaluation.types'
import type { GenerationMode } from '../../shared/types/generation.types'

export const evaluatorConfiguration: EvaluatorConfiguration = {
  deterministicChecks: 'planned', humanRubric: 'planned',
  llmJudge: { optional: true, model: null, promptVersion: null },
}

export function prepareBenchmark(input: AnalyticalEvidence): BenchmarkRun {
  const evidence = structuredClone(input)
  const generator = { model: null, promptVersion: null }
  const context = {
    datasetName: evidence.datasetName, scope: evidence.scope,
    supportingContext: evidence.supportingContext, requiredQualifications: evidence.requiredQualifications,
  }
  function prepareMethod<Mode extends GenerationMode>(method: Mode) {
    return {
      method, evidenceId: evidence.id, reportId: evidence.reportId,
      input: {
        ...(method === 'B1' || method === 'B3' ? { kpiTable: evidence.kpiResults } : {}),
        ...(method === 'B2' || method === 'M1' ? { structuredEvidence: { kpis: evidence.kpiResults, records: evidence.evidenceItems } } : {}),
        ...(method === 'B3' || method === 'M1' ? { context } : {}),
      },
      outputStatus: 'not-generated' as const, generator: { ...generator }, generatedText: null,
      metrics: evaluationMetrics.map((metric) => ({ metric, status: 'pending' as const, value: null })),
    }
  }
  return {
    benchmarkRunId: `prepared-benchmark-${crypto.randomUUID()}`,
    evidence, generator, evaluator: structuredClone(evaluatorConfiguration),
    runs: { B1: prepareMethod('B1'), B2: prepareMethod('B2'), B3: prepareMethod('B3'), M1: prepareMethod('M1') },
    status: 'prepared',
  }
}
