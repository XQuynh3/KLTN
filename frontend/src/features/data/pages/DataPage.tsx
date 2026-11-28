import { useMemo, useRef, useState } from 'react'
import {
  uploadDataset,
  type DatasetValidation,
} from '../../../api/backend'
import { ArrowUpFromLine, Upload, FileText, Eye, CalendarDays, Table2, ChartNoAxesColumnIncreasing, CircleAlert, SlidersHorizontal, Check, ChevronRight, Settings, Copy, CircleUserRound, X } from 'lucide-react'

export type Dataset = {
  name: string
  size: string
  columns: string[]
  rows: string[][]
  sample: boolean
  datasetId?: string
  backendStatus?: string
  validation?: DatasetValidation
}
const issues = [
 { title: 'Missing Values', description: 'Cells with empty, null or NaN values across all columns.', color: 'pink', icon: CircleAlert },
 { title: 'Duplicate Rows', description: 'Exact identical rows across all fields.', color: 'orange', icon: Copy },
 { title: 'Type Issues', description: 'Potential data type inconsistencies.', color: 'blue', icon: FileText },
 { title: 'Rule Violations', description: 'Values that do not meet defined business rules.', color: 'purple', icon: CircleUserRound },
]
function parseCsv(text: string) {
 const rows: string[][] = []; let row: string[] = []; let value = ''; let quoted = false
 for (let i = 0; i < text.length; i++) { const c = text[i]; if (c === '"') { if (quoted && text[i + 1] === '"') { value += '"'; i++ } else quoted = !quoted } else if (c === ',' && !quoted) { row.push(value); value = '' } else if ((c === '\n' || c === '\r') && !quoted) { if (c === '\r' && text[i + 1] === '\n') i++; row.push(value); if (row.some(v => v.trim())) rows.push(row); row = []; value = '' } else value += c }
 if (quoted) throw new Error('Unclosed quoted field in CSV.')
 row.push(value); if (row.some(v => v.trim())) rows.push(row)
 return rows
}
export default function DataPage({ dataset, onDatasetChange }: { dataset: Dataset | null; onDatasetChange: (dataset: Dataset) => void }) {
 const setDataset = onDatasetChange
 const missingColumns = useMemo(() => {
  if (!dataset) return []

  // Backend is the source of truth
  if (dataset.validation) {
    return Object.entries(dataset.validation.missing_values)
      .map(([name, count]) => ({
        name,
        count,
      }))
      .filter(column => column.count > 0)
      .sort((a, b) => b.count - a.count)
  }

  // Fallback for old/sample datasets
  const totals = new Array<number>(dataset.columns.length).fill(0)

  for (const row of dataset.rows) {
    dataset.columns.forEach((_, i) => {
      if (!row[i]?.trim() || /^(null|nan)$/i.test(row[i])) {
        totals[i]++
      }
    })
  }

  return dataset.columns
    .map((name, i) => ({
      name,
      count: totals[i],
    }))
    .filter(column => column.count > 0)
    .sort((a, b) => b.count - a.count)
}, [dataset])
 const [tab, setTab] = useState('validation')
 const [error, setError] = useState('')
 const [uploading, setUploading] = useState(false)
 const [detail, setDetail] = useState<number | null>(null)
 const [dragging, setDragging] = useState(false)
 const [applied, setApplied] = useState(false)
 const input = useRef<HTMLInputElement>(null)
 async function upload(file?: File) {
  if (!file) return

  if (!file.name.toLowerCase().endsWith('.csv')) {
    setError('Please choose a .csv file.')
    return
  }

  setUploading(true)
  setError('')

  try {
    const [text, uploadResponse] = await Promise.all([
      file.text(),
      uploadDataset(file),
    ])

    const rows = parseCsv(text.replace(/^\uFEFF/, ''))

    if (
      rows.length < 2 ||
      !rows[0].every(column => column.trim())
    ) {
      throw new Error(
        'CSV must include column headers and at least one data row.',
      )
    }

    setDataset({
      name: uploadResponse.file_name,
      size: `${(file.size / 1024).toFixed(1)} KB`,
      columns: rows[0],
      rows: rows.slice(1),
      sample: false,
      datasetId: uploadResponse.dataset_id,
      backendStatus: uploadResponse.status,
      validation: uploadResponse.validation,
    })

    setApplied(false)
    setTab('validation')
  } catch (e) {
    setError(
      e instanceof Error
        ? e.message
        : 'Unable to upload CSV.',
    )
  } finally {
    setUploading(false)
  }
}
 const tabs = [{id:'validation',label:'Data Validation',icon:CircleAlert},{id:'preprocessing',label:'Preprocessing',icon:SlidersHorizontal},{id:'preview',label:'Data Preview',icon:Table2},{id:'columns',label:'Column Details',icon:FileText}]
 const uploadControl = <>
  <input ref={input} type="file" accept=".csv" hidden onChange={e => { void upload(e.target.files?.[0]); e.target.value = '' }}/>
  <button disabled={uploading} className={`dropzone ${dragging ? 'dragging' : ''}`} onClick={() => input.current?.click()} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); void upload(e.dataTransfer.files[0]) }}><Upload size={35}/><strong>{uploading ? 'Uploading to backend...' : 'Choose a CSV file'}</strong><span>or drag and drop</span><span>Supports .csv files only</span></button>
 </>
 if (!dataset) return <>
  <header className="topbar"><div className="dataset-select">Active Dataset: <span className="no-dataset-label">No dataset selected</span></div><span className="empty-status">Awaiting upload</span></header>
  <main className="data-page empty-data-page">
   <div className="page-heading"><span className="heading-icon"><ArrowUpFromLine size={20}/></span><div><h1>1. Dataset &amp; Data Preparation</h1><p>Upload a CSV file, check data quality issues, and configure preprocessing before analysis.</p></div></div>
   <div className="dataset-grid"><section className="panel upload-panel"><h2>Upload Dataset</h2><p className="muted empty-upload-description">Start by uploading the dataset you want to analyze.</p><div className="empty-upload-control">{uploadControl}</div>{error && <p role="alert" className="error-message">{error}</p>}<div className="upload-hint"><FileText size={17}/><span>Include column headers in the first row of your CSV.</span></div></section>
   <section className="panel overview-panel empty-overview"><div><h2>Dataset Overview</h2><p className="muted">Key information about your dataset will appear here.</p></div><div className="empty-overview-content"><span className="empty-dataset-icon"><Table2 size={30}/></span><h3>No dataset uploaded</h3><p className="muted">Upload a CSV to see its rows, columns,<br/> and dataset information.</p><div className="empty-metrics"><div><span>Total Rows</span><strong>â€”</strong></div><div><span>Columns</span><strong>â€”</strong></div><div><span>File Size</span><strong>â€”</strong></div></div></div></section></div>
   <nav className="tabs" aria-label="Dataset tools">{tabs.map(t => <button key={t.id} className="tab" disabled><t.icon size={23}/>{t.label}</button>)}</nav>
  </main>
 </>
 const validation = dataset.validation

const missingCount = validation
  ? Object.values(validation.missing_values).reduce(
      (sum, count) => sum + count,
      0,
    )
  : missingColumns.reduce(
      (sum, column) => sum + column.count,
      0,
    )

const duplicateCount = validation
  ? validation.duplicate_rows
  : dataset.rows.length -
    new Set(
      dataset.rows.map(row => JSON.stringify(row)),
    ).size

const typeIssueCount = validation
  ? validation.type_issues.length
  : 0

const ruleViolationCount = validation
  ? Object.values(validation.rule_violations).reduce(
      (sum, count) => sum + count,
      0,
    )
  : 0

const counts = dataset.sample
  ? [1, 1, 1, 1]
  : [
      missingCount,
      duplicateCount,
      typeIssueCount,
      ruleViolationCount,
    ]

const totalRows = dataset.sample
  ? 44
  : validation?.row_count ?? dataset.rows.length
 return <>
 <header className="topbar"><label className="dataset-select">Active Dataset: <select value={dataset.name} onChange={() => {}}><option>{dataset.name}</option></select></label><span className="raw-badge">Raw only</span></header>
 <main className="data-page">
 <div className="page-heading"><span className="heading-icon"><ArrowUpFromLine size={20}/></span><div><h1>1. Dataset &amp; Data Preparation</h1><p>Upload a CSV file, check data quality issues, and configure preprocessing before analysis.</p></div></div>
 <div className="dataset-grid"><section className="panel upload-panel"><h2>Upload Dataset</h2><div className="upload-grid">
 <input ref={input} type="file" accept=".csv" hidden onChange={e => { void upload(e.target.files?.[0]); e.target.value = '' }}/>
 <button disabled={uploading} className={`dropzone ${dragging ? 'dragging' : ''}`} onClick={() => input.current?.click()} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); void upload(e.dataTransfer.files[0]) }}><Upload size={35}/><strong>{uploading ? 'Uploading to backend...' : 'Choose a CSV file'}</strong><span>or drag and drop</span><span>Supports .csv files only</span></button>
 <div className="file-card"><div className="file-heading">
  <span className="file-icon">
    <FileText size={25} />
  </span>

  <div>
    <strong>{dataset.name}</strong>

    <p className="muted">
      {dataset.size} ·{' '}
      {dataset.sample
        ? 'Uploaded 05:16 PM'
        : 'Uploaded just now'}
    </p>

    {dataset.datasetId && (
      <p className="muted">
        Backend ID: {dataset.datasetId}
      </p>
    )}
  </div>

  <span className="loaded-badge">
    {dataset.backendStatus === 'ready'
      ? 'Backend Ready'
      : 'Loaded'}
  </span>
</div><div className="file-stats"><div><span>Total Rows</span><strong>{totalRows}</strong></div><div><span>Columns</span><strong>{dataset.columns.length}</strong></div><div><span>File Size</span><strong>{dataset.size}</strong></div></div><button className="outline-button" onClick={() => setTab('preview')}><Eye size={19}/>Preview Data</button></div>
 </div>{error && <p role="alert" className="error-message">{error}</p>}</section>
 <section className="panel overview-panel"><div><h2>Dataset Overview</h2><p className="muted">Key information about the uploaded dataset.</p></div><div className="overview-row"><CalendarDays size={21}/><div><small>Date Range</small><p>{dataset.sample ? '01 Dec 2010   â€“   09 Dec 2011' : 'See uploaded date values in Data Preview'}</p></div></div><div className="overview-row"><Table2 size={21}/><div><small>Key Columns</small><div className="column-tags">{dataset.columns.slice(0,6).map((c,i) => <span key={i}>{c}</span>)}</div></div></div><div className="overview-row"><ChartNoAxesColumnIncreasing size={21}/><div><small>Unique Values {dataset.sample ? '(sample)' : ''}</small><p>{dataset.sample ? <>Countries: <b>8</b>  Products: <b>24</b><br/>Customers (non-missing): <b>37</b></> : <>{dataset.columns.slice(0,3).map((c,i) => <span key={i}>{c}: <b>{new Set(dataset.rows.map(r => r[i]).filter(Boolean)).size}</b><br/></span>)}</>}</p></div></div></section></div>
 <nav className="tabs" aria-label="Dataset tools">{tabs.map(t => <button key={t.id} className={`tab ${tab===t.id?'active':''}`} aria-current={tab===t.id?'page':undefined} onClick={() => setTab(t.id)}><t.icon size={23}/>{t.label}</button>)}</nav>
 <section className="panel tab-panel">
 {tab==='validation' && <><div className="validation-heading"><div><h2>Data Validation</h2><p className="muted">Check the data quality and identify potential issues in your dataset without modifying raw data.</p></div><div className="success-badge"><Check className="check-icon" size={25}/><div><strong>Dataset loaded successfully</strong><span>{totalRows} rows Â· {dataset.columns.length} columns</span></div></div></div>
 <div className="validation-cards">{issues.map((issue,i) => <article className="validation-card" key={issue.title}><span className={`issue-icon ${issue.color}`}><issue.icon size={21}/></span><div><h3>{issue.title}</h3><strong className="issue-count">{counts[i]}</strong><p>{issue.description}</p><button className="outline-button" onClick={() => setDetail(i)}>View Details<ChevronRight size={16}/></button></div></article>)}</div>
 <div className="validation-summary"><Check className="check-icon" size={30}/><div className="summary-copy"><small>Validation Summary</small><strong>Dataset is ready for preprocessing</strong><p className="muted">We detected {counts.reduce((a,b)=>a+b,0)} potential issues in total. Please review the details above and configure<br className="wide-break"/> how to handle them during preprocessing.</p></div><button className="primary-button" onClick={() => setTab('preprocessing')}><Settings size={19}/>Configure Preprocessing<ChevronRight size={20}/></button></div></>}
 {tab==='preview' && <><h2>Data Preview</h2><p className="muted">{dataset.sample ? 'The reference dataset is a UI example. Upload a CSV to preview actual records.' : `Showing the first ${Math.min(50,totalRows)} of ${totalRows} rows.`}</p><div className="table-scroll"><table><thead><tr>{dataset.columns.map((c,i)=><th key={i}>{c}</th>)}</tr></thead><tbody>{dataset.rows.slice(0,50).map((r,i)=><tr key={i}>{dataset.columns.map((_,j)=><td key={j}>{r[j] || 'â€”'}</td>)}</tr>)}</tbody></table></div></>}
 {tab==='columns' && <><h2>Column Details</h2><p className="muted">Structure and completeness of your dataset.</p><div className="table-scroll"><table><thead><tr><th>Column</th><th>Non-empty values</th><th>Unique values</th></tr></thead><tbody>{dataset.columns.map((c,i)=><tr key={i}><td>{c}</td><td>{dataset.sample?'Upload CSV to inspect':dataset.rows.filter(r=>r[i]?.trim()).length}</td><td>{dataset.sample?'â€”':new Set(dataset.rows.map(r=>r[i]).filter(Boolean)).size}</td></tr>)}</tbody></table></div></>}
 {tab==='preprocessing' && <><h2>Preprocessing</h2><p className="muted">Choose how to handle data quality issues. Raw data is preserved.</p><form onSubmit={e=>{e.preventDefault();setApplied(true)}}><div className="settings"><label><input type="checkbox" name="duplicates" defaultChecked/> Remove duplicate rows</label><label><input type="checkbox" name="missing"/> Exclude rows with missing values</label><label><input type="checkbox" name="rules"/> Exclude invalid numeric values</label></div><button className="primary-button" type="submit"><Check size={18}/>Save Configuration</button></form>{applied && <p className="notice" role="status">Configuration saved for this session. Processing will be available when the backend is connected.</p>}</>}
 </section></main>
 {detail!==null && <div className="modal-backdrop" onClick={()=>setDetail(null)}><section className={`modal ${detail===0 ? 'missing-values-modal' : ''}`} role="dialog" aria-modal="true" aria-label={issues[detail].title} onClick={e=>e.stopPropagation()} onKeyDown={e=>{if(e.key==='Escape')setDetail(null)}}><div className="modal-header"><h2>{issues[detail].title}</h2><button autoFocus className="icon-button" aria-label="Close details" onClick={()=>setDetail(null)}><X size={20}/></button></div><p>{counts[detail].toLocaleString('en-GB')} potential issue(s) detected.</p>{detail===0 && <div className="missing-values-table"><table><caption>Missing values by column</caption><thead><tr><th scope="col">Column</th><th scope="col">Missing values</th></tr></thead><tbody>{missingColumns.map(column=><tr key={column.name}><td>Missing {column.name}</td><td>{column.count.toLocaleString('en-GB')}</td></tr>)}{missingColumns.length===0 && <tr><td colSpan={2}>No missing values detected.</td></tr>}</tbody><tfoot><tr><th scope="row">Total missing cells</th><td>{counts[0].toLocaleString('en-GB')}</td></tr></tfoot></table></div>}<p>{issues[detail].description}</p><p>{dataset.sample ? 'These counts are sample values from the reference design. Upload a CSV to validate your own data.' : ['Empty cells and literal null / NaN values are counted as missing.','Rows are compared across all uploaded fields.','Rows with a different number of fields than the header are flagged.','Negative or non-numeric values in Quantity, UnitPrice / Price and Total are flagged for review. Negative quantities can represent legitimate cancellations or adjustments; these flags do not automatically mean invalid transactions.'][detail]}</p><button className="primary-button" onClick={()=>{setDetail(null);setTab('preprocessing')}}>Configure Preprocessing<ChevronRight size={18}/></button></section></div>}
 </>
}







