import type { AnalyticalEvidence } from '../../shared/types/analytics.types'
import type { calculate } from './calculations'
import { kpis } from './kpis'

export type AnalyticsReport = {
  kpi: number
  current: ReturnType<typeof calculate>
  previous: ReturnType<typeof calculate> | null
  start: string
  end: string
  priorStart: string
  priorEnd: string
  country: string
  product: string
}

const days = (start: string, end: string) => Math.round((Date.parse(end) - Date.parse(start)) / 86400000) + 1

export function toAnalyticalEvidence(report: AnalyticsReport, datasetName: string, firstDate: string, lastDate: string): AnalyticalEvidence {
  const { current, previous, kpi } = report
  const value = current.values[kpi] ?? null
  const comparisonValue = previous?.values[kpi] ?? null
  const absoluteChange = value !== null && comparisonValue !== null ? value - comparisonValue : null
  const kpiId = `KPI0${kpi + 1}`
  const unit = kpi < 3 ? 'GBP' : kpi > 5 ? '%' : kpi === 3 ? 'units' : kpi === 4 ? 'invoices' : 'customers'
  const reportId = `analytics-report-${crypto.randomUUID()}`
  return {
    id: `${reportId}-evidence`, reportId, datasetName, provenance: 'deterministic-analytics',
    scope: {
      description: `${datasetName}: ${kpis[kpi][0]}; ${report.country || 'All Countries'}; ${report.product || 'All Products'}`,
      period: { start: report.start, end: report.end },
      ...(previous ? { comparisonPeriod: { start: report.priorStart, end: report.priorEnd } } : {}),
      filters: { country: report.country ? [report.country] : [], product: report.product ? [report.product] : [] },
    },
    kpiResults: [{
      id: kpiId, label: kpis[kpi][0], definition: kpis[kpi][1], value, unit,
      ...(previous ? { comparisonValue, absoluteChange, percentageChange: absoluteChange !== null && comparisonValue !== null && comparisonValue !== 0 ? absoluteChange / comparisonValue * 100 : null } : {}),
    }],
    supportingContext: [
      { id: 'C1', label: 'Cancellation-to-Gross Ratio', value: current.cancellationRatio, unit: '%' },
      { id: 'C2', label: 'Customer-ID Missing Rate', value: current.missingRate, unit: '%' },
      { id: 'C3', label: 'Reporting Coverage', value: days(report.start, report.end), unit: 'days' },
      { id: 'C4', label: 'Non-C Negative Adjustment', value: current.adjustment, unit: 'GBP' },
      { id: 'C5-zero', label: 'Price Data-Quality: zero price', value: current.zeroPrice, unit: 'rows' },
      { id: 'C5-negative', label: 'Price Data-Quality: negative price', value: current.negativePrice, unit: 'rows' },
    ],
    requiredQualifications: [
      `Customer count excludes unidentified purchases (${current.missing} of ${current.eligible} eligible lines).`,
      'Values reflect uploaded transactions; data completeness is not independently verified.',
      ...(report.start < firstDate || report.end > lastDate ? [`Current period exceeds dataset coverage (${firstDate} – ${lastDate}). Dates outside this range have no source data.`] : []),
      ...(previous && (report.priorStart < firstDate || report.priorEnd > lastDate) ? ['Comparison period exceeds dataset coverage; this comparison uses incomplete source coverage.'] : []),
      ...(previous && days(report.start, report.end) !== days(report.priorStart, report.priorEnd) ? ['Periods have unequal day counts; raw totals are not a like-for-like daily comparison.'] : []),
      ...(previous && comparisonValue === 0 ? ['Comparison value is zero; percentage growth is undefined.'] : []),
      ...(current.rows.length === 0 ? ['No transactions found for this date range and filters.'] : []),
    ],
    evidenceItems: [
      { id: 'E01', title: `${kpis[kpi][0]} · current period`, description: `${value ?? 'Undefined'} ${unit}; rows: ${current.rows.length}`, kpiIds: [kpiId] },
      ...(previous ? [{ id: 'E02', title: `${kpis[kpi][0]} · comparison period`, description: `${comparisonValue ?? 'Undefined'} ${unit}; rows: ${previous.rows.length}`, kpiIds: [kpiId] }] : []),
    ],
  }
}
