import type { Dataset } from '../data/pages/DataPage'
export type Transaction = { invoice: string; product: string; date: string; quantity: number; price: number; customer: string; country: string }
export function readTransactions(dataset: Dataset) {
 const normalized = dataset.columns.map(c=>c.toLowerCase().replace(/[\s_]/g,''))
 const index = (names: string[]) => normalized.findIndex(c=>names.includes(c))
 const indices = { invoice: index(['invoiceno','invoice']), product: index(['stockcode']), date: index(['invoicedate']), quantity: index(['quantity']), price: index(['unitprice','price']), customer: index(['customerid']), country: index(['country']) }
 const missing = Object.entries(indices).filter(([,i])=>i<0).map(([key])=>key)
 if(missing.length) return { rows: [] as Transaction[], error: `Missing required columns: ${missing.join(', ')}.` }
 const rows: Transaction[] = []; let invalid = 0
 for (const raw of dataset.rows) {
  const dateValue = raw[indices.date]?.trim() ?? ''
  // Accept ISO dates and the UCI CSV month/day/year convention.
  const iso = dateValue.match(/^(\d{4})-(\d{2})-(\d{2})/)
  const us = dateValue.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/)
  const date = iso ? `${iso[1]}-${iso[2]}-${iso[3]}` : us ? `${us[3]}-${us[1].padStart(2,'0')}-${us[2].padStart(2,'0')}` : ''
  const quantity = Number(raw[indices.quantity]); const price = Number(raw[indices.price])
  const parsed = new Date(`${date}T00:00:00Z`)
  if(!date || !Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0,10)!==date || !raw[indices.quantity]?.trim() || !raw[indices.price]?.trim() || !Number.isFinite(quantity) || !Number.isFinite(price) || !raw[indices.invoice]?.trim()) { invalid++; continue }
  const customer = raw[indices.customer]?.trim() ?? ''
  rows.push({ invoice:raw[indices.invoice].trim(), product:raw[indices.product]?.trim() ?? '', date, quantity, price, customer:/^(null|nan)$/i.test(customer)?'':customer, country:raw[indices.country]?.trim() ?? '' })
 }
 return { rows, error: '', invalid }
}
export function calculate(rows: Transaction[], start: string, end: string, country: string, product: string) {
 const scoped = rows.filter(r=>r.date>=start && r.date<=end && (!country || r.country===country) && (!product || r.product===product))
 const eligible = scoped.filter(r=>!r.invoice.toUpperCase().startsWith('C') && r.quantity>0 && r.price>0)
 const gross = eligible.reduce((s,r)=>s+r.quantity*r.price,0)
 const cancellation = scoped.filter(r=>r.invoice.toUpperCase().startsWith('C') && r.quantity<0 && r.price>0).reduce((s,r)=>s+Math.abs(r.quantity*r.price),0)
 const net = scoped.filter(r=>r.price>0).reduce((s,r)=>s+r.quantity*r.price,0)
 const missing = eligible.filter(r=>!r.customer).length
 return { values:[gross,cancellation,net,eligible.reduce((s,r)=>s+r.quantity,0),new Set(eligible.map(r=>r.invoice)).size,new Set(eligible.filter(r=>r.customer).map(r=>r.customer)).size,gross?100:null,gross?100:null], rows:scoped, eligible:eligible.length, missing, cancellationRatio:gross?cancellation/gross*100:null, missingRate:eligible.length?missing/eligible.length*100:null, adjustment:scoped.filter(r=>!r.invoice.toUpperCase().startsWith('C') && r.quantity<0 && r.price>0).reduce((s,r)=>s+Math.abs(r.quantity*r.price),0), zeroPrice:scoped.filter(r=>r.price===0).length, negativePrice:scoped.filter(r=>r.price<0).length }
}
