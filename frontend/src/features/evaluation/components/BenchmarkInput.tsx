import type { AnalyticalEvidence } from '../../../shared/types/analytics.types'
import { formatEvidenceValue, formatEvidenceDescription } from '../../ai-summary/components/formatEvidenceValue'

export default function BenchmarkInput({ evidence }: { evidence: AnalyticalEvidence }) {
  return <section className="evaluation__card" aria-labelledby="benchmark-input-title">
    <h2 id="benchmark-input-title">Deterministic analytical input / reference evidence</h2>
    <p className="evaluation__note">Actual results from Analytics. The four method inputs use these precomputed values without recalculating KPIs.</p>
    <dl className="evaluation__details">
      <div><dt>Evidence / report ID</dt><dd>{evidence.id} / {evidence.reportId}</dd></div>
      <div><dt>Dataset</dt><dd>{evidence.datasetName ?? 'Not supplied'}</dd></div>
      <div><dt>Current period</dt><dd>{evidence.scope.period.start} to {evidence.scope.period.end}</dd></div>
      <div><dt>Comparison period</dt><dd>{evidence.scope.comparisonPeriod ? `${evidence.scope.comparisonPeriod.start} to ${evidence.scope.comparisonPeriod.end}` : 'Single-period analysis'}</dd></div>
      <div><dt>Scope</dt><dd>{evidence.scope.description}</dd></div>
      <div><dt>Filters</dt><dd>{Object.entries(evidence.scope.filters).map(([key, values]) => values.length ? `${key}: ${values.join(', ')}` : key === 'country' ? 'All Countries' : key === 'product' ? 'All Products' : `${key}: All`).join('; ') || 'All Countries; All Products'}</dd></div>
      <div><dt>Reference KPIs</dt><dd>{evidence.kpiResults.map((kpi) => <div key={kpi.id}>
        <p><strong>{kpi.id} / {kpi.label}</strong>: {formatEvidenceValue(kpi.value, kpi.unit)}</p><p>{kpi.definition}</p>
        {kpi.comparisonValue !== undefined && <>
          <p>Comparison: {formatEvidenceValue(kpi.comparisonValue, kpi.unit)}</p>
          <p>Absolute change: {formatEvidenceValue(kpi.absoluteChange, kpi.unit)}</p>
          <p>Percentage change: {formatEvidenceValue(kpi.percentageChange, '%')}</p>
        </>}
      </div>)}</dd></div>
      <div><dt>Reference item IDs</dt><dd>{evidence.evidenceItems.map((item) => item.id).join(', ')}</dd></div>
    </dl>
    {evidence.supportingContext && <><h3>Supporting context</h3><dl className="evaluation__details">{evidence.supportingContext.map((item) => <div key={item.id}><dt>{item.label}</dt><dd>{formatEvidenceValue(item.value, item.unit)}</dd></div>)}</dl></>}
    <h3>Evidence references</h3><ul>{evidence.evidenceItems.map((item) => <li key={item.id}><strong>{item.id}: {item.title}</strong><p>{formatEvidenceDescription(item.description)}</p><p>Linked KPIs: {item.kpiIds.join(', ') || 'None'}</p></li>)}</ul>
    <h3>Input qualifications</h3><ul>{evidence.requiredQualifications.map((text) => <li key={text}>{text}</li>)}</ul>
  </section>
}
