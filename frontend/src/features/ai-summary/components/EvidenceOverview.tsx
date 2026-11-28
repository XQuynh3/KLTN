import type { AnalyticalEvidence } from '../../../shared/types/analytics.types'
import { formatEvidenceValue } from './formatEvidenceValue'

function formatPeriod({ start, end }: AnalyticalEvidence['scope']['period']) {
  if (!start && !end) return 'Not configured'
  if (!start) return `Through ${end} (start not configured)`
  if (!end) return `From ${start} (end not configured)`
  return `${start} to ${end}`
}

export default function EvidenceOverview({ evidence }: { evidence: AnalyticalEvidence }) {
  return <section className="ai-summary__card" aria-labelledby="evidence-overview-title">
    <div className="ai-summary__section-heading"><h2 id="evidence-overview-title">Report & evidence overview</h2><span className="ai-summary__badge">{evidence.provenance === 'prototype' ? 'Prototype only' : 'Analytical evidence'}</span></div>
    <dl className="ai-summary__overview">
      <div><dt>Report ID</dt><dd>{evidence.reportId}</dd></div>
      <div><dt>Evidence ID</dt><dd>{evidence.id}</dd></div>
      <div><dt>Scope</dt><dd>{evidence.scope.description}</dd></div>
      <div><dt>Evidence source</dt><dd>{evidence.provenance}</dd></div>
      {evidence.datasetName && <div><dt>Dataset</dt><dd>{evidence.datasetName}</dd></div>}
      <div><dt>Period</dt><dd>{formatPeriod(evidence.scope.period)}</dd></div>
      <div><dt>Comparison period</dt><dd>{evidence.scope.comparisonPeriod ? formatPeriod(evidence.scope.comparisonPeriod) : 'Not supplied'}</dd></div>
      <div><dt>Filters</dt><dd>{Object.entries(evidence.scope.filters).map(([key, values]) => values.length ? `${key}: ${values.join(', ')}` : key === 'country' ? 'All Countries' : key === 'product' ? 'All Products' : `${key}: All`).join('; ') || 'All Countries; All Products'}</dd></div>
    </dl>
    <h3>KPI results</h3>
    <dl className="ai-summary__overview">{evidence.kpiResults.map((kpi) => <div key={kpi.id}><dt>{kpi.label}</dt><dd>{formatEvidenceValue(kpi.value, kpi.unit, 'Unavailable')}</dd><p className="ai-summary__note">{kpi.definition}</p></div>)}</dl>
    {evidence.kpiResults.filter((kpi) => kpi.comparisonValue !== undefined).map((kpi) => <dl className="ai-summary__overview" key={kpi.id}>
      <div><dt>Comparison: {kpi.label}</dt><dd>{formatEvidenceValue(kpi.comparisonValue, kpi.unit)}</dd></div>
      <div><dt>Absolute change</dt><dd>{formatEvidenceValue(kpi.absoluteChange, kpi.unit)}</dd></div>
      <div><dt>Percentage change</dt><dd>{formatEvidenceValue(kpi.percentageChange, '%')}</dd></div>
    </dl>)}
    {evidence.supportingContext && <><h3>Supporting context</h3><dl className="ai-summary__overview">{evidence.supportingContext.map((item) => <div key={item.id}><dt>{item.label}</dt><dd>{formatEvidenceValue(item.value, item.unit)}</dd></div>)}</dl></>}
    <h3>Required qualifications</h3><ul>{evidence.requiredQualifications.map((text) => <li key={text}>{text}</li>)}</ul>
  </section>
}
