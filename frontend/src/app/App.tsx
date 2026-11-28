import { useEffect, useRef, useState } from 'react'
import Sidebar, { type SidebarItem } from '../components/layout/Sidebar'
import DataPage, { type Dataset } from '../features/data/pages/DataPage'
import AnalyticsPage from '../features/analytics/AnalyticsPage'
import AISummaryPage from '../features/ai-summary/pages/AISummaryPage'
import ReviewWorkspacePage from '../features/evaluation/pages/ReviewWorkspacePage'
import { experimentContext, getSnapshot, type BaselineResults, type ExperimentContext } from '../api/experiments'
import { loadDataset, saveDataset } from './datasetStorage'
import '../styles/globals.css'

const EXPERIMENT_KEY = 'retail-experiment-v2'
function App() {
  const [activePage, setActivePage] = useState<SidebarItem>(() => {
    try {
      const saved = localStorage.getItem('retail-active-page')
      return saved === 'analytics' || saved === 'ai-summary' || saved === 'evaluation' ? saved : 'data'
    } catch { return 'data' }
  })
  const [dataset, setDataset] = useState<Dataset | null>(null)
  const [restoring, setRestoring] = useState(true)
  const [storageError, setStorageError] = useState('')
  const [experiment, setExperiment] = useState<ExperimentContext | null>(null)
  const [reviewSnapshotId, setReviewSnapshotId] = useState('')
  const [reviewRunId, setReviewRunId] = useState('')
  const [reviewRunIds, setReviewRunIds] = useState<string[]>([])
  const experimentRef = useRef<ExperimentContext | null>(null)
  useEffect(() => { experimentRef.current = experiment }, [experiment])
  const [results, setResults] = useState<BaselineResults>({})

  useEffect(() => {
    let active = true
    const controller = new AbortController()
    loadDataset().then(async saved => {
      if (!active) return
      setDataset(saved)
      try {
        const raw = sessionStorage.getItem(EXPERIMENT_KEY)
        if (!raw || !saved?.datasetId) return
        const stored: unknown = JSON.parse(raw)
        if (!stored || typeof stored !== 'object' || !('snapshotId' in stored) || !('datasetId' in stored) || stored.datasetId !== saved.datasetId || typeof stored.snapshotId !== 'string') return
        const snapshot = await getSnapshot(stored.snapshotId, controller.signal)
        const readiness = typeof stored === 'object' && stored !== null && 'referenceReadiness' in stored
          ? (stored as { referenceReadiness?: ExperimentContext['referenceReadiness'] }).referenceReadiness : undefined
        if (active && snapshot.identity.dataset_id === saved.datasetId) setExperiment(experimentContext(snapshot, readiness))
      } catch {
        if (active) setStorageError('The previous experiment could not be restored. Prepare it again on Experiment Setup.')
      }
    }).catch(() => {
      if (active) setStorageError('Unable to restore the saved dataset. Please upload it again.')
    }).finally(() => { if (active) setRestoring(false) })
    return () => { active = false; controller.abort() }
  }, [])

  useEffect(() => {
    try { localStorage.setItem('retail-active-page', activePage) } catch { /* Navigation remains available. */ }
  }, [activePage])
  useEffect(() => {
    if (restoring) return
    try {
      if (experiment) sessionStorage.setItem(EXPERIMENT_KEY, JSON.stringify({ datasetId: experiment.datasetId, snapshotId: experiment.snapshotId, referenceReadiness: experiment.referenceReadiness }))
      else sessionStorage.removeItem(EXPERIMENT_KEY)
    } catch { /* The in-memory context remains usable. */ }
  }, [experiment, restoring])

  function invalidateExperiment() {
    setExperiment(null)
    setResults({})
  }
  function updateDataset(next: Dataset) {
    setDataset(next)
    invalidateExperiment()
    setStorageError('')
    void saveDataset(next).catch(() => setStorageError('Dataset loaded, but browser storage failed. Upload again after refresh.'))
  }
  return <div className="app-shell">
    <Sidebar activeItem={activePage} onNavigate={page => {
      setReviewSnapshotId(page === 'evaluation' && activePage === 'ai-summary' ? experiment?.snapshotId ?? '' : '')
      setReviewRunId('')
      setReviewRunIds([])
      setActivePage(page)
    }}/>
    {restoring ? <main className="placeholder-page" role="status">Restoring your workspace…</main> : <div className="app-workspace">
      {storageError && <p className="error-message" role="alert" style={{ padding: '12px 24px' }}>{storageError}</p>}
      {activePage === 'data' ? <DataPage dataset={dataset} onDatasetChange={updateDataset}/> : activePage === 'analytics' ? <AnalyticsPage
        key={dataset?.datasetId ?? 'no-dataset'} dataset={dataset} experiment={experiment}
        onUpload={() => setActivePage('data')} onInvalidateExperiment={invalidateExperiment}
        onPrepareExperiment={context => { setExperiment(context); setResults({}); setActivePage('ai-summary') }}/>
        : activePage === 'ai-summary' ? <main style={{ padding: '32px' }}><AISummaryPage experiment={experiment} results={results} onResultsChange={setResults} isSnapshotCurrent={snapshotId => experimentRef.current?.snapshotId === snapshotId} onGoToAnalytics={() => setActivePage('analytics')} onGoToReview={(snapshotId, runId, runIds) => { setReviewSnapshotId(snapshotId); setReviewRunId(runId ?? ''); setReviewRunIds(runIds ?? (runId ? [runId] : [])); setActivePage('evaluation') }}/></main>
          : <ReviewWorkspacePage initialSnapshotId={reviewSnapshotId} initialRunId={reviewRunId} initialRunIds={reviewRunIds}/>}
    </div>}
  </div>
}
export default App
