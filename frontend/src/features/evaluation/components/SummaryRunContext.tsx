import { generationModes, type SummaryRun } from '../../../shared/types/generation.types'
import { evaluationMetrics, type EvaluationRun } from '../../../shared/types/evaluation.types'

export default function SummaryRunContext({ run }: { run: SummaryRun | null }) {
  if (!run) return <section className="evaluation__card" aria-labelledby="summary-context-title">
    <h2 id="summary-context-title">Latest Application Summary</h2>
    <h3>No summary has been generated yet</h3>
    <p>Open AI Summary and choose Generate Summary to preview a narrative for the current analysis. Benchmark inputs can be prepared without a summary.</p>
  </section>
  const method = generationModes.find((item) => item.id === run.mode)
  const evaluation: EvaluationRun = {
    id: `pending-${run.id}`, summaryRunId: run.id, reportId: run.reportId, evidenceId: run.evidenceId,
    status: 'pending', metrics: evaluationMetrics.map((metric) => ({ metric, status: 'pending', value: null })),
  }
  return <section className="evaluation__card" aria-labelledby="summary-context-title">
    <h2 id="summary-context-title">Latest Application Summary</h2>
    <p className="evaluation__note">Review context for the latest Page 3 output. Its selected mode is recorded below; it is not a completed four-method benchmark execution and is not assigned to a planned scenario.</p>
    <dl className="evaluation__details">
      <div><dt>Summary run ID</dt><dd>{run.id}</dd></div>
      <div><dt>Report identifier</dt><dd>{run.reportId}</dd></div>
      <div><dt>Generation method</dt><dd>{run.mode} — {method?.label}</dd></div>
      <div><dt>Output status</dt><dd>{run.outputStatus === 'demo' || run.metadata?.source === 'static UI sample' ? 'Static frontend preview — no model called' : 'Model output (reported by SummaryRun metadata)'}</dd></div>
      <div><dt>Model</dt><dd>{run.metadata?.model ?? 'Not configured'}</dd></div>
      <div><dt>Prompt version</dt><dd>{run.metadata?.promptVersion ?? 'Not configured'}</dd></div>
      <div><dt>Output source</dt><dd>{run.metadata?.source ?? 'Not supplied'}</dd></div>
      <div><dt>Generation config</dt><dd>{JSON.stringify(run.metadata?.config ?? {})}</dd></div>
      <div><dt>Evidence / report identifier</dt><dd>{run.evidenceId} / {run.reportId}</dd></div>
      <div><dt>Evidence references</dt><dd>{run.evidenceReferences.join(', ') || 'None'}</dd></div>
    </dl>
    <div className="evaluation__placeholder"><h3>Summary output</h3><p>{run.generatedText}</p></div>
    <dl className="evaluation__metrics">{evaluation.metrics.map((item) => <div key={item.metric}><dt>{item.metric}</dt><dd>{item.status === 'pending' ? 'Pending real evaluation' : 'Unavailable'}</dd></div>)}</dl>
  </section>
}
