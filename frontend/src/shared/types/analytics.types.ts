export type ReportScope = {
  description: string
  period: { start: string | null; end: string | null }
  comparisonPeriod?: { start: string | null; end: string | null }
  filters: Record<string, string[]>
}

export type KPIResult = {
  id: string
  label: string
  value: number | null
  unit: string
  comparisonValue?: number | null
  absoluteChange?: number | null
  percentageChange?: number | null
  definition: string
}

export type EvidenceItem = {
  id: string
  title: string
  description: string
  kpiIds: string[]
}

// IDs and KPI links are scoped to this evidence package.
// Null values/dates mean unavailable, never zero or a measured result.
export type AnalyticalEvidence = {
  id: string
  reportId: string
  scope: ReportScope
  kpiResults: KPIResult[]
  requiredQualifications: string[]
  evidenceItems: EvidenceItem[]
  datasetName?: string
  supportingContext?: { id: string; label: string; value: number | null; unit: string }[]
  provenance: 'prototype' | 'deterministic-analytics'
}
