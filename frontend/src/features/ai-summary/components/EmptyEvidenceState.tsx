import { ArrowRight, FileSearch } from 'lucide-react'

type EmptyEvidenceStateProps = { onGoToAnalytics?: () => void }

function EmptyEvidenceState({ onGoToAnalytics }: EmptyEvidenceStateProps) {
  return (
    <div className="ai-summary__card ai-summary__empty">
      <div className="ai-summary__empty-icon"><FileSearch size={36} aria-hidden="true" /></div>
      <h2>No Analytical Evidence Prepared</h2>
      <p>Summaries are generated only from precomputed analytical evidence, not raw records. Prepare KPIs and evidence in Analytics before generating a summary.</p>
      <button className="ai-summary__primary" type="button" onClick={onGoToAnalytics} disabled={!onGoToAnalytics}>
        Go to Analytics <ArrowRight size={16} aria-hidden="true" />
      </button>
    </div>
  )
}

export default EmptyEvidenceState
