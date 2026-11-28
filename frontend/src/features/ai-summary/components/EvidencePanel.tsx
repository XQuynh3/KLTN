import type { AnalyticalEvidence } from '../../../shared/types/analytics.types'
import { formatEvidenceDescription } from './formatEvidenceValue'

export default function EvidencePanel({ evidence }: { evidence: AnalyticalEvidence }) {
  return <aside className="ai-summary__card" aria-labelledby="references-title">
    <div className="ai-summary__section-heading"><h2 id="references-title">Evidence references</h2><span className="ai-summary__badge">{evidence.provenance}</span></div>
    <ul className="ai-summary__references">{evidence.evidenceItems.map((item) => <li key={item.id}>
      <span className="ai-summary__reference-id">{item.id}</span><div><h3>{item.title}</h3><p>{evidence.provenance === 'deterministic-analytics' ? formatEvidenceDescription(item.description) : item.description}</p><p>Linked KPIs: {item.kpiIds.join(', ') || 'None'}</p></div>
    </li>)}</ul>
    {evidence.evidenceItems.length === 0 && <p>No evidence items supplied.</p>}
  </aside>
}
