import { generationModes } from '../../../shared/types/generation.types'
import { evaluationMetrics, type BenchmarkRun } from '../../../shared/types/evaluation.types'

export default function EvaluationResults({ run, view }: { run: BenchmarkRun | null; view: 'outputs' | 'matrix' }) {
  if (!run && view === 'outputs') return <section className="evaluation__card" aria-label="Benchmark preparation status"><h2>No method inputs prepared yet</h2><p>Choose Prepare All Methods to inspect four input representations of the current analysis. Model not configured.</p></section>

  return <>
    {view === 'matrix' && <section className="evaluation__card" aria-labelledby="comparison-title">
      <h2 id="comparison-title">Reliability Comparison Matrix</h2>
      <p><strong>Pending real evaluation</strong></p>
      <p className="evaluation__note">{run ? `Shared evidence ${run.evidence.id}. ` : ''}No scoring or ranking performed.</p>
      <div className="evaluation__table-scroll" tabIndex={0} role="region" aria-label="All-method comparison matrix">
        <table className="evaluation__matrix">
          <caption>Reliability metrics for B1/B2/B3/M1 on the current analysis</caption>
          <thead><tr><th scope="col">Metric</th>{generationModes.map((method) => <th scope="col" key={method.id}>{method.id}</th>)}</tr></thead>
          <tbody>{evaluationMetrics.map((metric) => <tr key={metric}>
            <th scope="row">{metric}</th>
            {generationModes.map((method) => <td key={method.id}>Pending real evaluation</td>)}
          </tr>)}</tbody>
        </table>
      </div>
    </section>}
    {view === 'outputs' && run && <section className="evaluation__card" aria-labelledby="inspection-title">
      <h2 id="inspection-title">Prepared method input inspection</h2>
      <p className="evaluation__note">Inputs only. No model call performed. Payloads retain raw deterministic values; null means undefined or unavailable.</p>
      <div className="evaluation__grid">{generationModes.map((method) => {
        const output = run.runs[method.id]
        return <article className="evaluation__placeholder" key={method.id} aria-labelledby={`output-${method.id}`}>
          <h3 id={`output-${method.id}`}>{method.id} — {method.label}</h3>
          <dl className="evaluation__details">
            <div><dt>Evidence ID</dt><dd>{output.evidenceId}</dd></div>
            <div><dt>Report ID</dt><dd>{output.reportId}</dd></div>
            <div><dt>Input representation</dt><dd>{method.label}</dd></div>
            <div><dt>Output status</dt><dd>{output.outputStatus === 'not-generated' ? 'Not generated — model not configured' : 'Generated'}</dd></div>
            <div><dt>Generator model</dt><dd>{output.generator.model ?? 'Not configured'}</dd></div>
            <div><dt>Prompt version</dt><dd>{output.generator.promptVersion ?? 'Not configured'}</dd></div>
          </dl>
          <details><summary>Prepared input payload</summary><pre className="evaluation__payload">{JSON.stringify({ method: output.method, evidenceId: output.evidenceId, reportId: output.reportId, ...output.input }, null, 2)}</pre></details>
          {output.outputStatus === 'generated' && output.generatedText !== null ? <><h4>Generated output</h4><p>{output.generatedText}</p></> : <p>Awaiting generated output</p>}
        </article>
      })}</div>
      <p className="evaluation__note">Preparation ID: {run.benchmarkRunId} · Source: current deterministic analysis.</p>
    </section>}
  </>
}
