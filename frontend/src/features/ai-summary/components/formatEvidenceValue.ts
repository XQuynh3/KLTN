export function formatEvidenceValue(value: number | null | undefined, unit: string, unavailable = 'Undefined'): string {
  if (value == null) return unavailable
  if (unit === 'GBP') return value.toLocaleString('en-GB', { style: 'currency', currency: 'GBP', minimumFractionDigits: 2, maximumFractionDigits: 2 })
  if (unit === '%') return `${value.toFixed(2)}%`
  return `${value.toLocaleString('en-GB', unit === 'rows' ? { maximumFractionDigits: 0 } : {})} (${unit})`
}

// Format the deterministic adapter's reference text without changing the evidence.
export function formatEvidenceDescription(description: string): string {
  return description.replace(/^(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?|Undefined) (GBP|%|units|invoices|customers); rows: (\d+)$/i,
    (_match, value: string, unit: string, rows: string) => `${formatEvidenceValue(value === 'Undefined' ? null : Number(value), unit)}; rows: ${Number(rows).toLocaleString('en-GB', { maximumFractionDigits: 0 })}`)
}
