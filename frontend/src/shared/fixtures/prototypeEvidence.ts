import type { AnalyticalEvidence } from '../types/analytics.types'

// Frontend-only fixture. No dataset was analyzed; all KPI values are unavailable.
export const prototypeEvidence: AnalyticalEvidence = {
  id: 'prototype-evidence-01',
  reportId: 'prototype-retail-report-01',
  provenance: 'prototype',
  scope: {
    description: 'Prototype retail overview — reporting dates and filters are not configured.',
    period: { start: null, end: null },
    filters: {},
  },
  kpiResults: [
    { id: 'KPI01', label: 'KPI01 — Gross Positive Sales Value', value: null, unit: 'currency not configured', definition: 'Gross positive sales value under report inclusion rules; rules are not configured in this prototype.' },
    { id: 'KPI05', label: 'KPI05 — Sales Invoice Count', value: null, unit: 'invoices', definition: 'Sales invoice count under report inclusion rules; rules are not configured in this prototype.' },
  ],
  requiredQualifications: [
    'Prototype only: no business values or conclusions are available.',
    'Reporting dates, filters, currency, and transaction inclusion rules must be configured before interpretation.',
  ],
  evidenceItems: [
    { id: 'E1', title: 'KPI evidence', description: 'KPI structure only; all measured values are unavailable.', kpiIds: ['KPI01', 'KPI05'] },
    { id: 'E2', title: 'Analytical findings', description: 'No analytical findings have been computed.', kpiIds: [] },
    { id: 'E3', title: 'Report context', description: 'Reporting scope is unconfigured; consult required qualifications.', kpiIds: [] },
  ],
}
