import { useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { ExperimentApiError, generateBaseline, getBaselineRun, isAnyBaselinePending, isBaselinePending, releaseBaseline, type AnalyticalView, type BaselineMethod, type BaselineResults, type BaselineRun, type ExperimentContext } from '../../../api/experiments'
import './AISummaryPage.css'

type Props = {
  experiment: ExperimentContext | null
  results: BaselineResults
  onResultsChange: Dispatch<SetStateAction<BaselineResults>>
  isSnapshotCurrent: (snapshotId: string) => boolean
  onGoToAnalytics: () => void
  onGoToReview: (snapshotId: string, runId?: string, runIds?: string[]) => void
}
const METHODS: BaselineMethod[] = ['B1', 'B2', 'B3']
const LABELS: Record<BaselineMethod, string> = {
  B1: 'B1 — Direct Analytical Prompting',
  B2: 'B2 — Query-Focused Fact Selection',
  B3: 'B3 — Iterative Tool-Augmented Reasoning',
}
function Tables({ tables }: { tables: AnalyticalView[] }) {
  return <>{tables.map(table => {
    const columns = [...new Set(table.rows.flatMap(row => Object.keys(row)))]
    return <div className="ai-summary__table-scroll" key={table.view_ref}>
      <p><strong>{table.group_by}</strong> · {table.view_ref}</p>
      <table><thead><tr>{columns.map(col => <th key={col} scope="col">{col}</th>)}</tr></thead>
        <tbody>{table.rows.map((row, index) => <tr key={index}>{columns.map(col => <td key={col}>{typeof row[col] === 'object' ? JSON.stringify(row[col]) : String(row[col] ?? '—')}</td>)}</tr>)}</tbody></table>
      {!table.rows.length && <p>No rows in the scoped result.</p>}
    </div>
  })}</>
}

export default function AISummaryPage({ experiment, results, onResultsChange, isSnapshotCurrent, onGoToAnalytics, onGoToReview }: Props) {
  const [busy, setBusy] = useState(false)
  const [expanded, setExpanded] = useState<Partial<Record<BaselineMethod, boolean>>>({})
  const pending = useRef<BaselineMethod | null>(null)

  async function generateMethod(method: BaselineMethod) {
    if (!experiment || pending.current || isAnyBaselinePending()) return
    pending.current = method
    setBusy(true)
    onResultsChange(previous => ({ ...previous, [method]: { loading: true } }))
    try {
      const run = await generateBaseline(experiment.snapshotId, method)
      if (run.snapshot_id !== experiment.snapshotId || run.method !== method) throw new Error('Response does not match the prepared experiment.')
      if (isSnapshotCurrent(experiment.snapshotId)) onResultsChange(previous => ({ ...previous, [method]: { run, loading: false } }))
    } catch (e) {
      const error = e instanceof Error ? e.message : 'Unable to generate this baseline.'
      let failedRun: BaselineRun | undefined
      if (e instanceof ExperimentApiError && e.runId) {
        try {
          const failed = await getBaselineRun(e.runId)
          if (failed.snapshot_id === experiment.snapshotId && failed.method === method) failedRun = failed
        } catch { /* Preserve the original error. */ }
      }
      if (isSnapshotCurrent(experiment.snapshotId)) onResultsChange(previous => ({ ...previous, [method]: { run: failedRun, error, loading: false } }))
    } finally {
      releaseBaseline(experiment.snapshotId, method)
      setBusy(false)
      if (pending.current === method) pending.current = null
    }
  }

  if (!experiment) return <section className="ai-summary ai-summary__empty">
    <h1>3. Baseline Results</h1><p>Prepare an experiment with an uploaded dataset before running baselines.</p>
    <button className="ai-summary__primary" type="button" onClick={onGoToAnalytics}>Go to Experiment Setup</button>
  </section>
  const scope = `${experiment.start} to ${experiment.end}${experiment.comparisonStart ? `; comparison ${experiment.comparisonStart} to ${experiment.comparisonEnd}` : ''}; Country: ${experiment.country || 'All Countries'}; Product: ${experiment.product || 'All Products'}`
  return <section className="ai-summary" aria-labelledby="ai-summary-title">
    <header className="ai-summary__header"><h1 id="ai-summary-title">3. Baseline Results</h1><p>All three methods use the same prepared question, frozen dataset and authorized scope.</p></header>
    <div className="ai-summary__card"><button className="ai-summary__secondary" type="button" onClick={() => onGoToReview(experiment.snapshotId, undefined, METHODS.flatMap(method => results[method]?.run?.run_id ? [results[method]!.run!.run_id] : []))}>Review this experiment in Page 4</button></div>
    <section className="ai-summary__card" aria-label="Scenario context">
      <div className="ai-summary__section-heading"><h2>Experiment context</h2><span className="ai-summary__badge">Prepared</span></div>
      <dl className="ai-summary__context"><div><dt>Scenario ID</dt><dd>{experiment.scenarioId}</dd></div><div><dt>Question type</dt><dd>{experiment.questionType}</dd></div><div className="ai-summary__context-wide"><dt>Analytical question</dt><dd>{experiment.question}</dd></div><div className="ai-summary__context-wide"><dt>Scope</dt><dd>{scope}</dd></div><div><dt>Dataset ID</dt><dd>{experiment.datasetId}</dd></div><div><dt>Snapshot ID</dt><dd>{experiment.snapshotId}</dd></div></dl>
    </section>
    <div className="ai-summary__card"><h2>Baseline generation</h2><p className="ai-summary__note">Choose B1, B2 or B3 below. Only one baseline runs at a time; other results are preserved. B3 may take several minutes while provider requests are paced. Leaving this page will not cancel the run.</p></div>
    {experiment.referenceReadiness?.status === 'blocked' && <div className="error-message" role="alert"><strong>Reference readiness blocked</strong><p>{experiment.referenceReadiness.reason}</p>{experiment.referenceReadiness.differences && <details><summary>Prerequisite differences</summary><pre>{JSON.stringify(experiment.referenceReadiness.differences, null, 2)}</pre></details>}</div>}
    {experiment.referenceReadiness?.status === 'ready' && <p className="ai-summary__note" role="status">Reference readiness: ready · {experiment.referenceReadiness.reference_version}</p>}
    {!experiment.referenceReadiness && <p className="error-message" role="alert">Reference readiness has not been validated for this restored experiment. Re-prepare it on Page 2 before generating evaluation outputs.</p>}
    {METHODS.map(method => {
      const result = results[method]
      const run = result?.run
      const status = result?.loading ? 'Generating…' : result?.error ? 'Failed' : run?.status ?? 'Not generated'
      return <section className="ai-summary__card" aria-labelledby={`${method}-title`} key={method}>
        <div className="ai-summary__section-heading"><h2 id={`${method}-title`}>{LABELS[method]}</h2><div className="ai-summary__method-actions"><span className="ai-summary__badge" role="status">{status}</span><button className="ai-summary__primary" type="button" disabled={busy || isAnyBaselinePending() || experiment.referenceReadiness?.status !== 'ready'} title={experiment.referenceReadiness?.status !== 'ready' ? (experiment.referenceReadiness?.reason ?? 'Reference readiness has not been validated. Re-prepare this experiment before generation.') : undefined} onClick={() => void generateMethod(method)}>{result?.loading || isBaselinePending(experiment.snapshotId, method) ? `Generating ${method}…` : result?.error ? `Retry ${method}` : run ? `Regenerate ${method}` : `Generate ${method}`}</button></div></div>
        {result?.error && <p className="error-message" role="alert">{result.error}</p>}
        {run?.is_mock && <p className="ai-summary__note">Backend mock mode — plumbing output, not a research summary.</p>}
        <div className="ai-summary__summary-body"><p>{run?.summary ?? (result?.loading ? 'Waiting for the backend response…' : 'No summary returned yet.')}</p></div>
        <dl className="ai-summary__metadata">
          {method === 'B2' && <><div><dt>Candidate facts</dt><dd>{run?.candidate_fact_count ?? 'Not available'}</dd></div><div><dt>Selected facts</dt><dd>{run?.selected_facts.length ?? 'Not available'}</dd></div></>}
          {method === 'B3' && <><div><dt>Operation count (excluding finish)</dt><dd>{run?.operation_count ?? 'Not available'}</dd></div><div><dt>Planner steps (including finish)</dt><dd>{run?.planner_step_count ?? 'Not available'}</dd></div></>}
          <div><dt>Model</dt><dd>{run?.model ?? 'Not available'}</dd></div><div><dt>Finish reason</dt><dd>{run?.finish_reason ?? 'Not available'}</dd></div>
          {run && <div><dt>Run ID</dt><dd>{run.run_id}</dd></div>}
        </dl>
        {run && <button className="ai-summary__secondary" type="button" onClick={() => onGoToReview(experiment.snapshotId, run.run_id)}>Review this saved run in Page 4</button>}
        <button className="ai-summary__secondary" type="button" disabled={!run} aria-expanded={!!expanded[method]} onClick={() => setExpanded(previous => ({ ...previous, [method]: !previous[method] }))}>{expanded[method] ? 'Hide Details' : method === 'B1' ? 'View Input' : method === 'B2' ? 'View Selected Facts' : 'View Operation Trace'}</button>
        {expanded[method] && run && <div className="ai-summary__detail">
          {method === 'B1' && <Tables tables={run.generation_input?.tables ?? []}/>}
          {method === 'B2' && <><h3>Selected facts</h3><ul className="ai-summary__fact-list">{run.selected_facts.map(f => <li key={f.fact_id}><strong>{f.fact_id} · relevance {f.relevance_score.toFixed(3)}</strong><span>{f.text}</span></li>)}</ul>{!run.selected_facts.length && <p>No facts selected.</p>}</>}
          {method === 'B3' && <><h3>Operation trace</h3><ol className="ai-summary__trace">{run.operation_trace.map(step => <li key={step.step}><code>{step.action?.tool ?? 'planner'}({JSON.stringify(step.action?.arguments ?? {})})</code><p>{step.status}{step.error_code ? ` — ${step.error_code}` : ''}</p>{step.result && <details><summary>Intermediate result</summary><pre>{JSON.stringify(step.result, null, 2)}</pre></details>}</li>)}</ol>{!run.operation_trace.length && <p>No operations recorded.</p>}</>}
        </div>}
      </section>
    })}
  </section>
}
