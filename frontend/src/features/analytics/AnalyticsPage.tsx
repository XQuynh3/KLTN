import { useEffect, useRef, useState } from 'react'
import { Box, CalendarDays, Database, Globe, Play } from 'lucide-react'
import type { Dataset } from '../data/pages/DataPage'
import { experimentContext, getScenarios, prepareExperiment, type Catalogue, type ExperimentContext } from '../../api/experiments'
import './analytics.css'

type Props = { dataset: Dataset | null; experiment: ExperimentContext | null; onUpload: () => void; onInvalidateExperiment: () => void; onPrepareExperiment: (context: ExperimentContext) => void }

export default function AnalyticsPage({ dataset, experiment, onUpload, onInvalidateExperiment, onPrepareExperiment }: Props) {
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null)
  const [scenarioId, setScenarioId] = useState(experiment?.scenarioId ?? 'S01')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const pending = useRef<AbortController | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    getScenarios(controller.signal).then(data => { if (!controller.signal.aborted) setCatalogue(data) }).catch((e: unknown) => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Unable to load scenarios.')
    })
    return () => { controller.abort(); pending.current?.abort() }
  }, [reload])
  const scenario = catalogue?.scenarios.find(s => s.scenario_id === scenarioId)
  const scope = scenario?.scope
  const ready = Boolean(dataset?.datasetId && scenario?.preparable && scope && !busy)

  async function prepare() {
    if (!dataset?.datasetId || !catalogue || !scenario || !ready) return
    const controller = new AbortController()
    pending.current = controller
    setBusy(true)
    setError('')
    try {
      const response = await prepareExperiment(dataset.datasetId, scenario.scenario_id, catalogue.catalogue_hash, controller.signal)
      if (!controller.signal.aborted) onPrepareExperiment(experimentContext(response.analytical_snapshot, response.reference_readiness))
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Unable to prepare experiment.')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  return <div className="analytics-root">
    <header className="topbar"><div className="dataset-select">Active Dataset: <strong>{dataset?.name ?? 'No dataset selected'}</strong></div><span className={dataset?.datasetId ? 'raw-badge' : 'empty-status'}>{dataset?.datasetId ? 'Dataset ready' : 'Upload required'}</span></header>
    <main className="analytics-page">
      <div className="an-heading"><h1>2. Experiment Setup</h1><p>Select a scenario and freeze the question, source dataset and authorized scope.</p></div>
      {error && <p className="error-message" role="alert">{error} <button type="button" onClick={() => { setError(''); setReload(n => n + 1) }}>Reload scenarios</button></p>}
      {!dataset?.datasetId && <p role="status">Upload a dataset to the backend before preparing an experiment. <button type="button" onClick={onUpload}>Go to Dataset</button></p>}
      <section className="panel an-panel">
        <div className="an-step"><span>1</span><div><h2>Analytical Question</h2><p>Scenario definitions are supplied by the backend.</p></div></div>
        <label className="an-label" htmlFor="scenario">Scenario</label>
        <select id="scenario" className="an-scenario-select" value={scenarioId} disabled={!catalogue || busy} onChange={e => { setScenarioId(e.target.value); setError(''); onInvalidateExperiment() }}>
          {!catalogue && <option value="S01">Loading scenarios…</option>}
          {catalogue?.scenarios.map(s => <option key={s.scenario_id} value={s.scenario_id}>{s.scenario_id} — {s.question} — {s.question_type}{!s.preparable ? ' (scope pending)' : ''}</option>)}
        </select>
        {scenario && <div className="an-question-card"><div><span>Scenario ID</span><strong>{scenario.scenario_id}</strong></div><div className="an-question-text"><span>Question</span><strong>{scenario.question}</strong></div><div><span>Question Type</span><strong className="an-type-badge">{scenario.question_type}</strong></div></div>}
        {scenario && !scenario.preparable && <p role="status">{scenario.unavailable_reason}</p>}
      </section>
      <section className="panel an-panel">
        <div className="an-step"><span>2</span><div><h2>Frozen Scope</h2><p>The selected scenario defines these values.</p></div></div>
        <div className="an-scope-grid">
          <div><label htmlFor="start-date">Start date</label><div className="an-date-control"><CalendarDays size={16}/><input id="start-date" type="date" value={scope?.analysis_period.start ?? ''} disabled readOnly/></div></div>
          <div><label htmlFor="end-date">End date</label><div className="an-date-control"><CalendarDays size={16}/><input id="end-date" type="date" value={scope?.analysis_period.end ?? ''} disabled readOnly/></div></div>
          {scope?.comparison_enabled && <><div><label htmlFor="comparison-start">Comparison start</label><input id="comparison-start" type="date" value={scope.comparison_period?.start ?? ''} disabled readOnly/></div><div><label htmlFor="comparison-end">Comparison end</label><input id="comparison-end" type="date" value={scope.comparison_period?.end ?? ''} disabled readOnly/></div></>}
          <div><label htmlFor="country"><Globe size={15}/> Country</label><input id="country" value={scope?.filters.country ?? 'All Countries'} disabled readOnly/></div>
          <div><label htmlFor="product"><Box size={15}/> Product</label><input id="product" value={scope?.filters.product ?? 'All Products'} disabled readOnly/></div>
        </div>
      </section>
      <section className="panel an-panel an-summary-panel">
        <div className="an-step"><span>3</span><div><h2>Experiment Summary</h2><p>Analytical tables, facts and tools run only when you generate baselines on Page 3.</p></div></div>
        <div className="an-summary-grid"><div><span>Dataset</span><strong><Database size={15}/>{dataset?.name ?? 'No dataset selected'}</strong></div><div><span>Scenario</span><strong>{scenarioId}</strong></div><div><span>Period</span><strong>{scope ? `${scope.analysis_period.start} – ${scope.analysis_period.end}` : 'Scope pending'}</strong></div><div><span>Methods</span><strong>B1 · B2 · B3</strong></div></div>
        <div className="an-prepare-row"><button className="an-primary" type="button" disabled={!ready} onClick={() => void prepare()}><Play size={16}/>{busy ? 'Preparing…' : 'Prepare Experiment'}</button></div>
      </section>
    </main>
  </div>
}
