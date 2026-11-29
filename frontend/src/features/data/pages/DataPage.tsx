import { useEffect, useMemo, useRef, useState } from 'react'
import {
  getStoredDataset,
  listStoredDatasets,
  uploadDataset,
  type DatasetValidation,
  type StoredDataset,
} from '../../../api/backend'
import { ArrowUpFromLine, Upload, FileText, Eye, CalendarDays, Table2, ChartNoAxesColumnIncreasing, CircleAlert, SlidersHorizontal, Check, ChevronRight, Settings, Copy, CircleUserRound, X, FolderOpen } from 'lucide-react'

export type Dataset = {
  name: string
  size: string
  columns: string[]
  rows: string[][]
  sample: boolean
  datasetId?: string
  backendStatus?: string
  validation?: DatasetValidation
  dateRange?: string
  previewNote?: string
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes} B`
}

function datasetFromStored(record: StoredDataset): Dataset {
  const columns = record.preprocessing?.canonical_columns?.length
    ? record.preprocessing.canonical_columns
    : Object.keys(record.validation?.missing_values ?? {})
  const start = record.metadata?.dataset_start
  const end = record.metadata?.dataset_end
  return {
    name: record.file_name || record.dataset_id,
    size: formatBytes(record.byte_size),
    columns,
    rows: [],
    sample: false,
    datasetId: record.dataset_id,
    backendStatus: record.status,
    validation: record.validation,
    dateRange: start && end ? `${start} – ${end}` : undefined,
    previewNote: 'Selected from backend storage. Row preview is skipped; validation uses stored metadata.',
  }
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
 const [selecting, setSelecting] = useState(false)
 const [storedDatasets, setStoredDatasets] = useState<StoredDataset[]>([])
 const [selectedStoredId, setSelectedStoredId] = useState('')
 const [listError, setListError] = useState('')
 const [detail, setDetail] = useState<number | null>(null)
 const [dragging, setDragging] = useState(false)
 const [applied, setApplied] = useState(false)
 const input = useRef<HTMLInputElement>(null)

 async function refreshStoredDatasets() {
  try {
    const records = await listStoredDatasets()
    setStoredDatasets(records)
    setListError('')
    setSelectedStoredId(current => {
      if (current && records.some(record => record.dataset_id === current)) return current
      if (dataset?.datasetId && records.some(record => record.dataset_id === dataset.datasetId)) {
        return dataset.datasetId
      }
      return records[0]?.dataset_id ?? ''
    })
  } catch (e) {
    setStoredDatasets([])
    setListError(e instanceof Error ? e.message : 'Unable to list stored datasets.')
  }
 }

 useEffect(() => {
  void refreshStoredDatasets()
  // Load once on mount; upload/select refresh explicitly.
  // eslint-disable-next-line react-hooks/exhaustive-deps
 }, [])

 async function selectStored(datasetId = selectedStoredId) {
  if (!datasetId) {
    setError('Choose a stored dataset first.')
    return
  }
  setSelecting(true)
  setError('')
  try {
    const record = await getStoredDataset(datasetId)
    setDataset(datasetFromStored(record))
    setSelectedStoredId(record.dataset_id)
    setApplied(false)
    setTab('validation')
    await refreshStoredDatasets()
  } catch (e) {
    setError(e instanceof Error ? e.message : 'Unable to select stored dataset.')
  } finally {
    setSelecting(false)
  }
 }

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
    await refreshStoredDatasets()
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
 const busy = uploading || selecting
 const storedPicker = (
  <div className="stored-dataset-picker">
   <div className="stored-dataset-heading">
    <FolderOpen size={18}/>
    <strong>Use stored dataset</strong>
   </div>
   <p className="muted">Pick a dataset already on this backend. Avoids re-uploading large CSVs through the tunnel.</p>
   {listError && <p role="alert" className="error-message">{listError}</p>}
   {storedDatasets.length === 0 && !listError ? (
    <p className="muted">No stored datasets found yet.</p>
   ) : (
    <div className="stored-dataset-controls">
     <label className="dataset-select">
      Stored datasets
      <select
        value={selectedStoredId}
        disabled={busy || storedDatasets.length === 0}
        onChange={e => setSelectedStoredId(e.target.value)}
      >
       {storedDatasets.map(record => (
        <option key={record.dataset_id} value={record.dataset_id}>
          {record.file_name || record.dataset_id} · {record.dataset_id} · {formatBytes(record.byte_size)} · {(record.validation?.row_count ?? 0).toLocaleString('en-GB')} rows
        </option>
       ))}
      </select>
     </label>
     <button
      type="button"
      className="outline-button"
      disabled={busy || !selectedStoredId}
      onClick={() => { void selectStored() }}
     >
      <FolderOpen size={16}/>
      {selecting ? 'Loading…' : 'Use selected dataset'}
     </button>
     <button type="button" className="outline-button" disabled={busy} onClick={() => { void refreshStoredDatasets() }}>
      Refresh list
     </button>
    </div>
   )}
  </div>
 )
 const uploadControl = <>
  <input ref={input} type="file" accept=".csv" hidden onChange={e => { void upload(e.target.files?.[0]); e.target.value = '' }}/>
  <button disabled={busy} className={`dropzone ${dragging ? 'dragging' : ''}`} onClick={() => input.current?.click()} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); void upload(e.dataTransfer.files[0]) }}><Upload size={35}/><strong>{uploading ? 'Uploading to backend...' : 'Choose a CSV file'}</strong><span>or drag and drop</span><span>Supports .csv files only</span></button>
  {storedPicker}
 </>
 if (!dataset) return <>
  <header className="topbar"><div className="dataset-select">Active Dataset: <span className="no-dataset-label">No dataset selected</span></div><span className="empty-status">Awaiting dataset</span></header>
  <main className="data-page empty-data-page">
   <div className="page-heading"><span className="heading-icon"><ArrowUpFromLine size={20}/></span><div><h1>1. Dataset &amp; Data Preparation</h1><p>Upload a CSV file or select a dataset already stored on the backend, then check data quality before analysis.</p></div></div>
   <div className="dataset-grid"><section className="panel upload-panel"><h2>Upload or select dataset</h2><p className="muted empty-upload-description">Start by uploading a CSV, or reuse a dataset that is already on this machine.</p><div className="empty-upload-control">{uploadControl}</div>{error && <p role="alert" className="error-message">{error}</p>}<div className="upload-hint"><FileText size={17}/><span>Include column headers in the first row of your CSV.</span></div></section>
   <section className="panel overview-panel empty-overview"><div><h2>Dataset Overview</h2><p className="muted">Key information about your dataset will appear here.</p></div><div className="empty-overview-content"><span className="empty-dataset-icon"><Table2 size={30}/></span><h3>No dataset selected</h3><p className="muted">Upload a CSV or choose a stored dataset<br/> to see rows, columns, and validation.</p><div className="empty-metrics"><div><span>Total Rows</span><strong>—</strong></div><div><span>Columns</span><strong>—</strong></div><div><span>File Size</span><strong>—</strong></div></div></div></section></div>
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
 <header className="topbar"><label className="dataset-select">Active Dataset: <select value={dataset.datasetId ?? ''} disabled={busy || storedDatasets.length === 0} onChange={e => { void selectStored(e.target.value) }}><option value={dataset.datasetId ?? ''}>{dataset.name}{dataset.datasetId ? ` (${dataset.datasetId})` : ''}</option>{storedDatasets.filter(record => record.dataset_id !== dataset.datasetId).map(record => <option key={record.dataset_id} value={record.dataset_id}>{record.file_name || record.dataset_id} ({record.dataset_id})</option>)}</select></label><span className="raw-badge">Backend ready</span></header>
 <main className="data-page">
 <div className="page-heading"><span className="heading-icon"><ArrowUpFromLine size={20}/></span><div><h1>1. Dataset &amp; Data Preparation</h1><p>Upload a CSV file or select a dataset already stored on the backend, then check data quality before analysis.</p></div></div>
 <div className="dataset-grid"><section className="panel upload-panel"><h2>Upload or select dataset</h2><div className="upload-grid">
 <input ref={input} type="file" accept=".csv" hidden onChange={e => { void upload(e.target.files?.[0]); e.target.value = '' }}/>
 <button disabled={busy} className={`dropzone ${dragging ? 'dragging' : ''}`} onClick={() => input.current?.click()} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); void upload(e.dataTransfer.files[0]) }}><Upload size={35}/><strong>{uploading ? 'Uploading to backend...' : 'Choose a CSV file'}</strong><span>or drag and drop</span><span>Supports .csv files only</span></button>
 <div className="file-card"><div className="file-heading">
  <span className="file-icon">
    <FileText size={25} />
  </span>

  <div>
    <strong>{dataset.name}</strong>

    <p className="muted">
      {dataset.size} ·{' '}
      {dataset.previewNote ? 'Selected from storage' : dataset.sample ? 'Uploaded 05:16 PM' : 'Uploaded just now'}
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
 </div>{storedPicker}{error && <p role="alert" className="error-message">{error}</p>}</section>
 <section className="panel overview-panel"><div><h2>Dataset Overview</h2><p className="muted">Key information about the active dataset.</p></div><div className="overview-row"><CalendarDays size={21}/><div><small>Date Range</small><p>{dataset.dateRange ?? (dataset.sample ? '01 Dec 2010 – 09 Dec 2011' : 'See uploaded date values in Data Preview')}</p></div></div><div className="overview-row"><Table2 size={21}/><div><small>Key Columns</small><div className="column-tags">{dataset.columns.slice(0,6).map((c,i) => <span key={i}>{c}</span>)}</div></div></div><div className="overview-row"><ChartNoAxesColumnIncreasing size={21}/><div><small>Unique Values {dataset.sample ? '(sample)' : ''}</small><p>{dataset.previewNote ? <span className="muted">{dataset.previewNote}</span> : dataset.sample ? <>Countries: <b>8</b>  Products: <b>24</b><br/>Customers (non-missing): <b>37</b></> : <>{dataset.columns.slice(0,3).map((c,i) => <span key={i}>{c}: <b>{new Set(dataset.rows.map(r => r[i]).filter(Boolean)).size}</b><br/></span>)}</>}</p></div></div></section></div>
 <nav className="tabs" aria-label="Dataset tools">{tabs.map(t => <button key={t.id} className={`tab ${tab===t.id?'active':''}`} aria-current={tab===t.id?'page':undefined} onClick={() => setTab(t.id)}><t.icon size={23}/>{t.label}</button>)}</nav>
 <section className="panel tab-panel">
 {tab==='validation' && <><div className="validation-heading"><div><h2>Data Validation</h2><p className="muted">Check the data quality and identify potential issues in your dataset without modifying raw data.</p></div><div className="success-badge"><Check className="check-icon" size={25}/><div><strong>Dataset loaded successfully</strong><span>{totalRows} rows Â· {dataset.columns.length} columns</span></div></div></div>
 <div className="validation-cards">{issues.map((issue,i) => <article className="validation-card" key={issue.title}><span className={`issue-icon ${issue.color}`}><issue.icon size={21}/></span><div><h3>{issue.title}</h3><strong className="issue-count">{counts[i]}</strong><p>{issue.description}</p><button className="outline-button" onClick={() => setDetail(i)}>View Details<ChevronRight size={16}/></button></div></article>)}</div>
 <div className="validation-summary"><Check className="check-icon" size={30}/><div className="summary-copy"><small>Validation Summary</small><strong>Dataset is ready for preprocessing</strong><p className="muted">We detected {counts.reduce((a,b)=>a+b,0)} potential issues in total. Please review the details above and configure<br className="wide-break"/> how to handle them during preprocessing.</p></div><button className="primary-button" onClick={() => setTab('preprocessing')}><Settings size={19}/>Configure Preprocessing<ChevronRight size={20}/></button></div></>}
 {tab==='preview' && <><h2>Data Preview</h2><p className="muted">{dataset.previewNote ? dataset.previewNote : dataset.sample ? 'The reference dataset is a UI example. Upload a CSV to preview actual records.' : `Showing the first ${Math.min(50,totalRows)} of ${totalRows} rows.`}</p>{dataset.rows.length === 0 ? <p className="muted">No local row preview for stored datasets. Validation and Prepare use the backend copy.</p> : <div className="table-scroll"><table><thead><tr>{dataset.columns.map((c,i)=><th key={i}>{c}</th>)}</tr></thead><tbody>{dataset.rows.slice(0,50).map((r,i)=><tr key={i}>{dataset.columns.map((_,j)=><td key={j}>{r[j] || '—'}</td>)}</tr>)}</tbody></table></div>}</>}
 {tab==='columns' && <><h2>Column Details</h2><p className="muted">Structure and completeness of your dataset.</p><div className="table-scroll"><table><thead><tr><th>Column</th><th>Non-empty values</th><th>Unique values</th></tr></thead><tbody>{dataset.columns.map((c,i)=><tr key={i}><td>{c}</td><td>{dataset.previewNote || dataset.sample ? 'See validation metadata' : dataset.rows.filter(r=>r[i]?.trim()).length}</td><td>{dataset.previewNote || dataset.sample ? '—' : new Set(dataset.rows.map(r=>r[i]).filter(Boolean)).size}</td></tr>)}</tbody></table></div></>}
 {tab==='preprocessing' && <><h2>Preprocessing</h2><p className="muted">Choose how to handle data quality issues. Raw data is preserved.</p><form onSubmit={e=>{e.preventDefault();setApplied(true)}}><div className="settings"><label><input type="checkbox" name="duplicates" defaultChecked/> Remove duplicate rows</label><label><input type="checkbox" name="missing"/> Exclude rows with missing values</label><label><input type="checkbox" name="rules"/> Exclude invalid numeric values</label></div><button className="primary-button" type="submit"><Check size={18}/>Save Configuration</button></form>{applied && <p className="notice" role="status">Configuration saved for this session. Processing will be available when the backend is connected.</p>}</>}
 </section></main>
 {detail!==null && <div className="modal-backdrop" onClick={()=>setDetail(null)}><section className={`modal ${detail===0 ? 'missing-values-modal' : ''}`} role="dialog" aria-modal="true" aria-label={issues[detail].title} onClick={e=>e.stopPropagation()} onKeyDown={e=>{if(e.key==='Escape')setDetail(null)}}><div className="modal-header"><h2>{issues[detail].title}</h2><button autoFocus className="icon-button" aria-label="Close details" onClick={()=>setDetail(null)}><X size={20}/></button></div><p>{counts[detail].toLocaleString('en-GB')} potential issue(s) detected.</p>{detail===0 && <div className="missing-values-table"><table><caption>Missing values by column</caption><thead><tr><th scope="col">Column</th><th scope="col">Missing values</th></tr></thead><tbody>{missingColumns.map(column=><tr key={column.name}><td>Missing {column.name}</td><td>{column.count.toLocaleString('en-GB')}</td></tr>)}{missingColumns.length===0 && <tr><td colSpan={2}>No missing values detected.</td></tr>}</tbody><tfoot><tr><th scope="row">Total missing cells</th><td>{counts[0].toLocaleString('en-GB')}</td></tr></tfoot></table></div>}<p>{issues[detail].description}</p><p>{dataset.sample ? 'These counts are sample values from the reference design. Upload a CSV to validate your own data.' : ['Empty cells and literal null / NaN values are counted as missing.','Rows are compared across all uploaded fields.','Rows with a different number of fields than the header are flagged.','Negative or non-numeric values in Quantity, UnitPrice / Price and Total are flagged for review. Negative quantities can represent legitimate cancellations or adjustments; these flags do not automatically mean invalid transactions.'][detail]}</p><button className="primary-button" onClick={()=>{setDetail(null);setTab('preprocessing')}}>Configure Preprocessing<ChevronRight size={18}/></button></section></div>}
 </>
}







