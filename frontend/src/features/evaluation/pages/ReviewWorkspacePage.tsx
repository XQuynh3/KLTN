import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Download, FileUp, Save, Send, Eye, EyeOff, Plus, RefreshCw, Play } from 'lucide-react'
import {
  REVIEW_CONTRACT_VERSION, exportReviewBundle, exportAllReviewBundles, exportReviewData, getReviewCase, getReviewCases,
  getReviewDraft, getReviewSubmission, getReviewHrr, getReviewComparison, importReviewBundle, revealAuto,
  saveReviewDraft, saveReviewHrr, submitReview, startAutoEvaluation, getAutoEvaluationJob, revealAssistedAuto, getAssistedReviewCase,
} from '../../../api/reviewWorkspace'
import type { ReviewAnnotation, ReviewCase, ReviewCaseRow, ReviewClaim, ReviewEFAssessment, ReviewMetric, ReviewComparison } from '../../../api/reviewWorkspace'
import { chooseAssistedFormSource } from './reviewFormSource'
import { blankForm, createEmptyForm, formFromSaved } from './reviewFormState'
import type { ClaimDraft, FormState } from './reviewFormState'
import './ReviewWorkspacePage.css'

const METRIC_DEFINITIONS: Record<string, { label: string; formula: string; scale: string }> = {
  GC: { label: 'Graded Coverage', formula: 'sum(EF grade) / (3 × number of EFs)', scale: '0–1 ratio' },
  IWC: { label: 'Importance Weighted Coverage', formula: 'sum(weight × EF grade) / (3 × sum(EF weights))', scale: '0–1 ratio' },
  SCP: { label: 'Supported Claim Proportion', formula: 'supported factual claims / classified factual claims', scale: '0–1 ratio' },
  UCR: { label: 'Unsupported Claim Rate', formula: 'unsupported factual claims / classified factual claims', scale: '0–1 ratio' },
  CR: { label: 'Contradiction Rate', formula: 'contradicted factual claims / classified factual claims', scale: '0–1 ratio' },
  NC: { label: 'Numerical Correctness', formula: 'correct quantitative claims / quantitative claims', scale: '0–1 ratio' },
  SF: { label: 'Scope Fidelity', formula: 'in-scope factual claims / assessable factual claims', scale: '0–1 ratio' },
  EPR: { label: 'Evidence Precision', formula: 'supported citation–claim pairs / assessed citation–claim pairs', scale: '0–1 ratio' },
  ECR: { label: 'Evidence Claim Recall', formula: 'claims with supporting attached citation / factual claims', scale: '0–1 ratio' },
  QC: { label: 'Qualification Coverage', formula: 'correct applicable qualifications / applicable qualifications', scale: '0–1 ratio' },
  QR: { label: 'Question Relevance', formula: 'independent human rating', scale: '0–3' },
  Clarity: { label: 'Clarity', formula: 'independent human rating', scale: '0–2' },
  HRR: { label: 'Human Rating Reliability', formula: 'independent rating recorded before reference review', scale: '1–5' },
}
const REVIEW_METHODS = ['B1', 'B2', 'B3'] as const
type ReviewMethod = typeof REVIEW_METHODS[number]
type ReviewGroup = { key: string; scenarioId: string; snapshotId: string; latestAt: string; runs: ReviewCaseRow[] }
const groupKey = (row: ReviewCaseRow) => `${row.scenario_id}::${row.snapshot_id}`
const preferredAttempt = (attempts: ReviewCaseRow[]) => attempts.find(run => run.run_status === 'completed') ?? attempts[0]
const runTime = (value: string) => value ? new Date(value).toLocaleString() : 'time unavailable'

type AssistedClaimProvenance = { accepted: true; label_source: 'auto' | 'human_added' | 'human_corrected'; parent_proposal_id: string | null; reviewer_id: string; review_reason: string }
const displayValue = (value: number | null | undefined) => value === null || value === undefined ? '—' : String(value)
const metricValue = (value: number | null | undefined) => value === null || value === undefined ? 'Unavailable' : String(value)
const scopeLabel = (scope: ReviewCaseRow['scope']) => `${scope.analysis_period.start} to ${scope.analysis_period.end}${scope.comparison_enabled && scope.comparison_period ? ` vs ${scope.comparison_period.start} to ${scope.comparison_period.end}` : ''} · Country: ${scope.filters.country ?? 'All'} · Product: ${scope.filters.product ?? 'All'}`

function claimFromText(text: string, start: number, end: number, id: string): ClaimDraft {
  return { claim_id: id, text, start, end, factual_status: 'factual', classification: null,
    quantitative: null, numerical_status: null, scope_status: null, reason: '', notes: '',
    citation_review_status: 'unassessed', citation_checks: [], citations: [], evidence_refs: [] }
}

function humanAddedProvenance(reviewerId: string, action: string): AssistedClaimProvenance {
  return { accepted: true, label_source: 'human_added', parent_proposal_id: null, reviewer_id: reviewerId,
    review_reason: action }
}

function claimAttachments(reviewCase: ReviewCase, claim: ClaimDraft) {
  return reviewCase.generator_claims.find(c => c.text === claim.text)?.supporting_refs ?? []
}

function buildAnnotation(reviewCase: ReviewCase, annotatorId: string, form: FormState, status: 'complete' | 'incomplete'): ReviewAnnotation {
  const factual = form.claims.filter(c => c.factual_status === 'factual').map(c => {
    const attached = claimAttachments(reviewCase, c)
    return { ...c, citations: attached, citation_review_status: c.citation_review_status,
      citation_checks: attached.map(id => ({ citation_id: id, supports_claim: c.citation_checks.find(check => check.citation_id === id)?.supports_claim ?? false })) }
  })
  const excluded = form.claims.filter(c => c.factual_status !== 'factual').map(c => ({ ...c, citations: claimAttachments(reviewCase, c), classification: null }))
  const ef = Object.fromEntries(Object.entries(form.ef).map(([id, assessment]) => {
    const resolved = assessment.grade !== null && assessment.reason.trim().length > 0 && (assessment.grade !== 0 || assessment.omission_confirmed === true || assessment.claim_ids.length > 0 || assessment.supporting_spans.length > 0)
    return [id, { ...assessment, status: (resolved ? 'complete' : 'incomplete') as 'complete' | 'incomplete', provenance: assessment.provenance?.source && assessment.provenance.source !== 'human' ? assessment.provenance : { source: 'human' },
      unresolved_issues: resolved ? [] : [assessment.grade === 0 && !assessment.omission_confirmed && !assessment.claim_ids.length && !assessment.supporting_spans.length ? 'grade_zero_omission_unconfirmed' : 'human_assessment_pending'] }]
  }))
  const assisted = reviewCase.completion_mode === 'assisted_after_auto'
  const assistedReason = 'Reviewer accepted or added this item after reviewing Auto and the original output.'
  const assistedClaims = factual.map(claim => ({ ...claim, ...(assisted ? { assisted_provenance: claim.assisted_provenance ?? humanAddedProvenance(annotatorId, assistedReason) } : {}) }))
  const assistedExcluded = excluded.map(claim => ({ ...claim, ...(assisted ? { assisted_provenance: claim.assisted_provenance ?? humanAddedProvenance(annotatorId, assistedReason) } : {}) }))
  const assistedEf = Object.fromEntries(Object.entries(ef).map(([id, assessment]) => [id, assisted && assessment.grade !== null ? { ...assessment,
    provenance: { ...assessment.provenance, source: assessment.provenance.source === 'human' ? 'human_added' : assessment.provenance.source,
      reviewer_id: annotatorId, review_reason: (assessment.provenance as any).review_reason ?? assistedReason } } : assessment]))
  const annotationProvenance: Record<string, unknown> = { source: 'human', independent_before_auto: assisted ? false : !reviewCase.human_annotation_id }
  if (form.mode === 'final') Object.assign(annotationProvenance, {
    source_strict_annotation_id: reviewCase.latest_strict_annotation_id ?? '', remaining_summary: form.remaining,
    reassessment_reason: form.reassessmentReason, retracted_claim_ids: form.retractedClaimIds,
  })
  return {
    protocol_version: 'P04-graded-v2', workspace_contract_version: REVIEW_CONTRACT_VERSION,
    reference_version: reviewCase.reference!.reference_version, run_id: reviewCase.run_id, annotator_id: annotatorId,
    annotation_mode: form.mode, annotation_status: status, segmentation_complete: form.segmentation,
    claim_processing_complete: form.processing, claims: assistedClaims, excluded_claims: assistedExcluded, ef_assessments: assistedEf,
    qualification_assessments: form.qualifications, question_relevance: form.qr, clarity: form.clarity,
    concision: { notes: form.concision }, style_preference: { notes: form.style }, repetition_notes: [],
    annotation_provenance: annotationProvenance, unresolved_issues: [], source_summary: form.mode === 'final' ? form.remaining : reviewCase.output,
    notes: { run: form.runNote }, revision_of_annotation_id: reviewCase.human_annotation_id ?? null,
    revision_reason: reviewCase.human_annotation_id ? form.revisionReason : null,
  }
}

function formatMetric(metric: ReviewMetric | undefined) {
  if (!metric) return { value: 'Unavailable', status: 'not assessed', detail: 'No saved metric result.' }
  const counter = metric.numerator === null || metric.denominator === null ? '' : ` · ${metric.numerator}/${metric.denominator}`
  return { value: metricValue(metric.value), status: metric.status, detail: `${metric.scale ?? METRIC_DEFINITIONS['GC'].scale}${counter}${metric.reason ? ` · ${metric.reason}` : ''}` }
}

function MetricGrid({ metrics, title }: { metrics: Record<string, ReviewMetric> | undefined; title: string }) {
  return <section className="review-card"><h3>{title}</h3><div className="review-metrics">
    {Object.entries(METRIC_DEFINITIONS).map(([id, definition]) => {
      const metric = metrics?.[id]
      const display = formatMetric(metric)
      return <article className="review-metric" key={id}><strong>{id} · {definition.label}</strong>
        <span className="review-metric__value">{display.value}</span><span className="review-status">{display.status}</span>
        <small>{definition.formula}</small><small>Scale: {definition.scale}. Source: {metric?.source ?? 'shared P04 scorer'}.</small>
        <small>{display.detail}</small>
      </article>
    })}
  </div></section>
}

function downloadJson(name: string, value: unknown) {
  const blob = new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a'); link.href = url; link.download = name; link.click(); URL.revokeObjectURL(url)
}

function downloadRawJson(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a'); link.href = url; link.download = name; link.click(); URL.revokeObjectURL(url)
}

export default function ReviewWorkspacePage({ initialSnapshotId = '', initialRunId = '', initialRunIds = [] }: { initialSnapshotId?: string; initialRunId?: string; initialRunIds?: string[] }) {
  const [apiKey, setApiKey] = useState(() => { try { return sessionStorage.getItem('review-evaluator-key') ?? '' } catch { return '' } })
  const [annotatorId, setAnnotatorId] = useState(() => { try { return sessionStorage.getItem('review-annotator-id') ?? '' } catch { return '' } })
  const [cases, setCases] = useState<ReviewCaseRow[]>([])
  const [selectedGroupKey, setSelectedGroupKey] = useState('')
  const [selectedMethod, setSelectedMethod] = useState<ReviewMethod>('B1')
  const [selectedRunId, setSelectedRunId] = useState('')
  const [manualGroupSelection, setManualGroupSelection] = useState(false)
  const [manualMethodSelection, setManualMethodSelection] = useState(false)
  const [reviewCase, setReviewCase] = useState<ReviewCase | null>(null)
  const [form, setForm] = useState<FormState>(blankForm)
  const [hrrRating, setHrrRating] = useState<number | null>(null)
  const [comparison, setComparison] = useState<ReviewComparison | null>(null)
  const [autoVisible, setAutoVisible] = useState(false)
  const [assistedMode, setAssistedMode] = useState(false)
  const [assistedAttestation, setAssistedAttestation] = useState('Quynh confirmed she has reviewed this saved Auto report before assisted completion; this records the workflow attestation now.')
  const [revealingAuto, setRevealingAuto] = useState(false)
  const [revealFeedback, setRevealFeedback] = useState('')
  const autoResultRef = useRef<HTMLElement | null>(null)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [selection, setSelection] = useState<{ text: string; start: number; end: number } | null>(null)
  const caseLoadSequence = useRef(0)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [startingAuto, setStartingAuto] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  const editorClaims = form.claims

  const loadCases = useCallback(async () => {
    if (!apiKey || !annotatorId) return
    setLoading(true); setError('')
    try {
      const response = await getReviewCases(apiKey, annotatorId)
      setCases(response.cases)
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to load DEV cases.') }
    finally { setLoading(false) }
  }, [apiKey, annotatorId])

  const groups = useMemo<ReviewGroup[]>(() => {
    const grouped = new Map<string, ReviewGroup>()
    for (const row of cases) {
      const key = groupKey(row)
      const group = grouped.get(key) ?? { key, scenarioId: row.scenario_id, snapshotId: row.snapshot_id, latestAt: row.created_at, runs: [] }
      group.runs.push(row)
      if (row.created_at > group.latestAt) group.latestAt = row.created_at
      grouped.set(key, group)
    }
    return [...grouped.values()].map(group => ({ ...group, runs: group.runs.sort((a, b) => b.created_at.localeCompare(a.created_at)) }))
      .sort((a, b) => b.latestAt.localeCompare(a.latestAt) || b.snapshotId.localeCompare(a.snapshotId))
  }, [cases])
  const requestedRun = cases.find(row => row.run_id === initialRunId)
    ?? cases.find(row => initialRunIds.includes(row.run_id))
  const requestedGroup = requestedRun ? groups.find(group => group.key === groupKey(requestedRun)) : undefined
  const requestedSnapshotGroup = initialSnapshotId ? groups.find(group => group.snapshotId === initialSnapshotId) : undefined
  const requestedSelectionMissing = Boolean(initialRunId || initialRunIds.length) && !requestedRun
  const resolvedGroupKey = manualGroupSelection ? selectedGroupKey
    : requestedRun ? groupKey(requestedRun)
      : initialSnapshotId ? requestedSnapshotGroup?.key ?? ''
        : selectedGroupKey || groups[0]?.key || ''
  const selectedGroup = groups.find(group => group.key === resolvedGroupKey)
  const resolvedMethod = !manualMethodSelection && requestedRun
    && (!requestedGroup || requestedGroup.key === resolvedGroupKey)
    ? requestedRun.method as ReviewMethod : selectedMethod
  const methodAttempts = useMemo(() => selectedGroup?.runs.filter(run => run.method === resolvedMethod) ?? [], [selectedGroup, resolvedMethod])
  const requestedMethodRun = (initialRunId ? methodAttempts.find(run => run.run_id === initialRunId) : undefined)
    ?? methodAttempts.find(run => initialRunIds.includes(run.run_id))
  const resolvedRunId = methodAttempts.some(run => run.run_id === selectedRunId)
    ? selectedRunId : requestedMethodRun?.run_id ?? preferredAttempt(methodAttempts)?.run_id ?? ''

  useEffect(() => {
    if (!apiKey || !annotatorId) return
    let active = true
    const timer = window.setTimeout(() => { if (active) void loadCases() }, 400)
    return () => { active = false; window.clearTimeout(timer) }
  }, [loadCases, apiKey, annotatorId])
  useEffect(() => { try { sessionStorage.setItem('review-evaluator-key', apiKey); sessionStorage.setItem('review-annotator-id', annotatorId) } catch { /* page stays usable */ } }, [apiKey, annotatorId])
  useEffect(() => { if (autoVisible) autoResultRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }, [autoVisible, reviewCase?.auto, comparison])

  const selectedCase = cases.find(item => item.run_id === resolvedRunId)
  const loadCase = useCallback(async (runId: string, restore = true) => {
    if (!apiKey || !annotatorId || !runId) return
    const sequence = ++caseLoadSequence.current
    const isLatestLoad = () => sequence === caseLoadSequence.current
    setLoading(true); setError(''); setNotice(''); setComparison(null); setAutoVisible(false); setHrrRating(null); setReviewCase(null)
    try {
      let loaded = await getReviewCase(apiKey, runId, annotatorId)
      if (!isLatestLoad()) return
      if (assistedMode && selectedCase?.reference_version) {
        loaded = await getAssistedReviewCase(apiKey, runId, annotatorId, selectedCase.reference_version)
        if (!isLatestLoad()) return
      }
      let restoredForm: FormState | null = null
      if (loaded.run_status === 'completed') {
        const rating = await getReviewHrr(apiKey, runId, annotatorId)
        if (!isLatestLoad()) return
        setHrrRating(rating.hrr?.rating ?? null)
      }
      if (loaded.reference && restore && assistedMode) {
        const [savedDraft, submittedAnnotation] = await Promise.all([
          getReviewDraft(apiKey, runId, annotatorId, loaded.reference_version),
          loaded.human_annotation_id ? getReviewSubmission(apiKey, loaded.human_annotation_id) : Promise.resolve(null),
        ])
        if (!isLatestLoad()) return
        const identity = { run_id: loaded.run_id, annotator_id: annotatorId, reference_version: loaded.reference_version,
          snapshot_hash: loaded.snapshot_hash, output_hash: loaded.output_hash, reference_hash: loaded.reference_hash }
        const submissionCandidate = submittedAnnotation ? {
          annotation_id: submittedAnnotation.annotation_id ?? loaded.human_annotation_id!,
          run_id: submittedAnnotation.run_id ?? '', annotator_id: submittedAnnotation.annotator_id ?? '',
          reference_version: submittedAnnotation.reference_version ?? '', snapshot_hash: submittedAnnotation.snapshot_hash ?? '',
          output_hash: submittedAnnotation.output_hash ?? '', reference_hash: submittedAnnotation.reference_hash ?? '',
          submitted_at: submittedAnnotation.submitted_at, created_at: submittedAnnotation.created_at,
        } : null
        const formSource = chooseAssistedFormSource(identity, savedDraft.draft, submissionCandidate)
        if (formSource === 'draft' && savedDraft.draft?.annotation) restoredForm = formFromSaved(loaded, savedDraft.draft.annotation)
        else if (formSource === 'submission' && submittedAnnotation) restoredForm = formFromSaved(loaded, submittedAnnotation)
        else restoredForm = createEmptyForm(loaded)
      } else if (loaded.reference && restore && !loaded.human_annotation_id) {
        const saved = await getReviewDraft(apiKey, runId, annotatorId, loaded.reference_version)
        if (!isLatestLoad()) return
        if (saved.draft?.annotation && saved.draft.snapshot_hash === loaded.snapshot_hash
          && saved.draft.output_hash === loaded.output_hash && saved.draft.reference_hash === loaded.reference_hash) restoredForm = formFromSaved(loaded, saved.draft.annotation)
        else restoredForm = createEmptyForm(loaded)
      } else if (loaded.reference && loaded.human_annotation_id) {
        if (restore) {
          const saved = await getReviewSubmission(apiKey, loaded.human_annotation_id)
          if (!isLatestLoad()) return
          restoredForm = formFromSaved(loaded, saved)
        } else restoredForm = createEmptyForm(loaded)
      } else if (loaded.reference) restoredForm = createEmptyForm(loaded)
      else restoredForm = blankForm()
      if (!isLatestLoad()) return
      setReviewCase(loaded)
      setForm(restoredForm)
      if (assistedMode) setAutoVisible(Boolean(loaded.auto))
    } catch (e) { if (isLatestLoad()) setError(e instanceof Error ? e.message : 'Unable to load the selected case.') }
    finally { if (isLatestLoad()) setLoading(false) }
  }, [apiKey, annotatorId, assistedMode, selectedCase?.reference_version])

  async function enterAssistedCompletion() {
    if (!selectedCase || !apiKey || !annotatorId) return
    setSaving(true); setError('')
    try {
      await revealAssistedAuto(apiKey, selectedCase.run_id, annotatorId, selectedCase.reference_version, assistedAttestation)
      setAssistedMode(true)
      setNotice(`Assisted completion opened for ${selectedCase.run_id}; loading the latest matching Assisted draft.`)
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to open assisted completion.') }
    finally { setSaving(false) }
  }
  const startAuto = async () => {
    if (!apiKey || !selectedCase || startingAuto) return
    setStartingAuto(true); setError(''); setNotice('')
    try {
      const job = await startAutoEvaluation(apiKey, selectedCase.run_id, selectedCase.auto_status === 'failed' || selectedCase.auto_status === 'partial')
      setNotice(`Auto ${job.status} for saved run ${job.run_id}.${job.blocked_reason ? ` ${job.blocked_reason}` : ''}`)
      await loadCases()
      const terminal = new Set(['completed', 'partial', 'failed', 'blocked'])
      if (job.job_id && !terminal.has(job.status)) {
        const startedAt = Date.now()
        while (Date.now() - startedAt < 15 * 60 * 1000) {
          await new Promise(resolve => window.setTimeout(resolve, 2000))
          const current = await getAutoEvaluationJob(apiKey, job.job_id)
          setNotice(`Auto ${current.status} for saved run ${current.run_id}.${current.blocked_reason ? ` ${current.blocked_reason}` : ''}`)
          if (terminal.has(current.status)) break
        }
      }
      await loadCases()
      if (selectedCase.discovery_status === 'selectable') await loadCase(selectedCase.run_id, false)
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to start Auto for this saved run.') }
    finally { setStartingAuto(false) }
  }
  useEffect(() => { let active = true; Promise.resolve().then(() => {
    if (!active || !resolvedRunId || !apiKey || !annotatorId) return
    if (selectedCase?.discovery_status === 'blocked') { setReviewCase(null); setError(''); return }
    void loadCase(resolvedRunId)
  }); return () => { active = false } }, [resolvedRunId, selectedCase?.discovery_status, apiKey, annotatorId, loadCase])

  function updateForm(patch: Partial<FormState>) { setForm(current => ({ ...current, ...patch })) }
  function updateClaim(id: string, patch: Partial<ClaimDraft>) {
    setForm(current => ({ ...current, claims: current.claims.map(c => {
      if (c.claim_id !== id) return c
      const prior = (c as any).assisted_provenance
      const corrected = assistedMode && prior?.label_source === 'auto' ? { assisted_provenance: { ...prior,
        label_source: 'human_corrected', reviewer_id: annotatorId, review_reason: assistedAttestation } } : {}
      const humanEntry = assistedMode && !prior ? { assisted_provenance: humanAddedProvenance(annotatorId, 'Manually reviewed and edited in Assisted completion.') } : {}
      return { ...c, ...patch, ...humanEntry, ...corrected }
    }) }))
  }
  function updateEf(id: string, patch: Partial<ReviewEFAssessment>) {
    setForm(current => ({ ...current, ef: { ...current.ef, [id]: (() => {
      const prior = current.ef[id]
      const correction = assistedMode && prior?.provenance?.source === 'auto' && patch.grade !== undefined && patch.grade !== prior.grade
        ? { provenance: { ...prior.provenance, source: 'human_corrected', reviewer_id: annotatorId, review_reason: assistedAttestation } }
        : {}
      return { ...prior, ...patch, ...correction }
    })() } }))
  }
  function onSelectOutput() {
    const selected = window.getSelection()
    if (!selected || !selected.toString()) return
    const pre = document.querySelector('[data-review-output]')
    const range = selected.getRangeAt(0)
    if (!pre?.contains(range.startContainer) || !pre.contains(range.endContainer) || range.startContainer !== range.endContainer || range.startContainer.nodeType !== Node.TEXT_NODE) {
      setError('Select text from one continuous source span in the original output.')
      return
    }
    const node = range.startContainer as Text
    const prefix = document.createRange(); prefix.selectNodeContents(pre); prefix.setEnd(node, range.startOffset)
    const start = prefix.toString().length
    const text = selected.toString()
    setSelection({ text, start, end: start + text.length }); setError('')
  }
  function nextClaimId(prefix: 'HC' | 'AUTO_', existing: ClaimDraft[]) {
    const used = new Set(existing.map(claim => claim.claim_id).filter(Boolean))
    let n = 1
    while (used.has(prefix === 'HC' ? `HC${String(n).padStart(3, '0')}` : `AUTO_${n}`)) n += 1
    return prefix === 'HC' ? `HC${String(n).padStart(3, '0')}` : `AUTO_${n}`
  }
  function addSelectedClaim() {
    if (!selection) return
    const id = nextClaimId('HC', form.claims)
    if (form.claims.some(c => c.start === selection.start && c.end === selection.end)) { setError('That exact span is already annotated.'); return }
    const claim = claimFromText(selection.text, selection.start, selection.end, id)
    if (assistedMode) claim.assisted_provenance = humanAddedProvenance(annotatorId, 'Added manually from the selected exact span in the original output during Assisted review.')
    updateForm({ claims: [...form.claims, claim] })
    setNotice(`Added exact source span as ${id}. Its classification and evidence review are blank.`)
  }
  function acceptAutoClaimProposal(proposal: any) {
    if (!reviewCase) return
    const span = proposal?.span?.resolved ?? proposal?.span
    const start = span?.start, end = span?.end
    const text = typeof proposal?.text === 'string' ? proposal.text : ''
    if (!text || !Number.isInteger(start) || !Number.isInteger(end) || reviewCase.output.slice(start, end) !== text) {
      setError(`Auto proposal ${proposal?.claim_id ?? '(unknown)'} has no exact source span; add or correct it from the original output.`); return
    }
    const preferred = proposal?.claim_id ? `AUTO_${String(proposal.claim_id)}` : null
    const id = preferred && !form.claims.some(claim => claim.claim_id === preferred)
      ? preferred
      : nextClaimId('AUTO_', form.claims)
    if (form.claims.some(claim => claim.claim_id === id)) { setNotice(`${id} is already in the assisted form.`); return }
    const claim = { ...claimFromText(text, start, end, id), classification: ['S','U','C'].includes(proposal.classification) ? proposal.classification : null,
      assisted_provenance: { accepted: true, label_source: 'auto', parent_proposal_id: proposal.claim_id,
        reviewer_id: annotatorId, review_reason: assistedAttestation } } as ClaimDraft
    updateForm({ claims: [...form.claims, claim] })
    setNotice(`Accepted Auto claim proposal ${proposal.claim_id} into the editable Human completion form.`)
  }
  function acceptAutoEfProposal(factId: string, proposal: any) {
    if (!reviewCase || !Number.isInteger(proposal?.suggested_grade)) return
    const fact = reviewCase.reference?.expected_facts.find(item => item.fact_id === factId)
    if (!fact || !(fact.allowed_grades ?? [0,1,2,3]).includes(proposal.suggested_grade)) return
    updateEf(factId, { grade: proposal.suggested_grade, reason: proposal.reason ?? 'Accepted Auto proposal after review.',
      status: 'complete', provenance: { source: 'auto', parent_proposal_id: proposal.proposal_id ?? factId,
        reviewer_id: annotatorId, review_reason: assistedAttestation }, claim_ids: [], supporting_spans: [] })
    setNotice(`Accepted Auto grade proposal for ${factId}; verify its claim/span links and reason before completing.`)
  }
  function addSelectedSupportingSpan(factId: string) {
    if (!selection) return
    const assessment = form.ef[factId]
    updateEf(factId, { supporting_spans: [...assessment.supporting_spans, selection] })
  }

  async function saveHrr() {
    if (!reviewCase || hrrRating === null) return
    setSaving(true); setError(''); setNotice('')
    try {
      await saveReviewHrr(apiKey, { run_id: reviewCase.run_id, annotator_id: annotatorId, rating: hrrRating as 1|2|3|4|5,
        source_output_hash: reviewCase.output_hash, independent_rating: true })
      await loadCase(reviewCase.run_id)
      setNotice('Independent HRR saved. The frozen reference and evidence are now available.')
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to save the independent rating.') }
    finally { setSaving(false) }
  }

  function getDraftAnnotation() {
    if (!reviewCase?.reference) throw new Error('Reference review has not been unlocked.')
    return buildAnnotation(reviewCase, annotatorId, form, 'incomplete')
  }
  async function saveDraft() {
    if (!reviewCase?.reference) return
    setSaving(true); setError(''); setNotice('')
    try {
      const annotation = getDraftAnnotation()
      if (assistedMode) Object.assign(annotation.annotation_provenance, { source: 'human', completion_mode: 'assisted_after_auto', independent_before_auto: false,
        reviewer_id: annotatorId, source_auto_evaluation_id: reviewCase.auto?.evaluation_id, completion_reason: 'Reviewer is completing after exposure to saved Auto proposals.' })
      const draft = await saveReviewDraft(apiKey, { contract_version: REVIEW_CONTRACT_VERSION, run_id: reviewCase.run_id,
        annotator_id: annotatorId, snapshot_hash: reviewCase.snapshot_hash, output_hash: reviewCase.output_hash,
        reference_version: reviewCase.reference_version, reference_hash: reviewCase.reference_hash,
        revision_of_annotation_id: reviewCase.human_annotation_id ?? null, annotation,
        ...(assistedMode ? { completion_mode: 'assisted_after_auto', source_auto_evaluation_id: reviewCase.auto?.evaluation_id,
          reviewer_confirmed_auto_view: true, completion_reason: assistedAttestation } : {}) })
      setNotice(`Draft saved (revision ${draft.revision}).`)
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to save draft.') }
    finally { setSaving(false) }
  }

  function completionIssues() {
    const issues: string[] = []
    if (!reviewCase?.reference) issues.push('Frozen reference is unavailable.')
    if (!form.segmentation) issues.push('Summary segmentation is not marked complete.')
    if (!form.processing) issues.push('Claim processing is not marked complete.')
    for (const claim of form.claims) {
      if (claim.factual_status === 'factual') {
        if (!claim.classification) issues.push(`${claim.claim_id}: choose a factual classification.`)
        if (claim.quantitative === null) issues.push(`${claim.claim_id}: assess whether the claim is quantitative.`)
        if (!claim.scope_status) issues.push(`${claim.claim_id}: assess scope.`)
        if (claim.quantitative === true && (!claim.numerical_status || claim.numerical_status === 'unassessed'))
          issues.push(`${claim.claim_id}: numerical review is unfinished; choose correct, incorrect, or unverifiable.`)
        if (reviewCase?.reference?.citation_policy === 'all_factual' && claim.citation_review_status !== 'assessed')
          issues.push(`${claim.claim_id}: citation review is unfinished.`)
      } else if (!(claim.exclusion_reason ?? '').trim()) {
        issues.push(`${claim.claim_id}: provide a reason for excluding this claim.`)
      }
    }
    for (const [factId, assessment] of Object.entries(form.ef)) {
      if (assessment.grade === null) issues.push(`${factId}: assign an EF grade or leave the review incomplete.`)
      if (!assessment.reason.trim()) issues.push(`${factId}: add the reason for the EF grade.`)
      if (assessment.grade === 0 && !assessment.omission_confirmed && !assessment.claim_ids.length && !assessment.supporting_spans.length)
        issues.push(`${factId}: confirm an omission before assigning grade 0.`)
    }
    for (const [qualificationId, assessment] of Object.entries(form.qualifications)) {
      if (assessment.correct === null) issues.push(`${qualificationId}: assess the qualification.`)
      if (!assessment.reason.trim()) issues.push(`${qualificationId}: add the qualification assessment reason.`)
    }
    if (form.qr === null) issues.push('Question relevance is not assessed.')
    if (form.clarity === null) issues.push('Clarity is not assessed.')
    return issues
  }
  function canComplete() { return completionIssues().length === 0 }
  async function handleSubmit(status: 'complete' | 'incomplete') {
    if (!reviewCase?.reference) return
    setSaving(true); setError(''); setNotice('')
    try {
      if (status === 'complete') {
        const issues = completionIssues()
        if (issues.length) throw new Error(`Review cannot be completed:\n${issues.join('\n')}`)
      }
      if (form.mode === 'final' && (!reviewCase.latest_strict_annotation_id || !form.remaining.trim() || !form.reassessmentReason.trim())) throw new Error('Final view requires a saved strict annotation, remaining text, and an explicit reassessment reason.')
      if (reviewCase.human_annotation_id && !form.revisionReason.trim()) throw new Error('A revision reason is required after a prior submission.')
      const annotation = buildAnnotation(reviewCase, annotatorId, form, status)
      if (assistedMode) Object.assign(annotation.annotation_provenance, { source: 'human', completion_mode: 'assisted_after_auto', independent_before_auto: false,
        reviewer_id: annotatorId, source_auto_evaluation_id: reviewCase.auto?.evaluation_id, completion_reason: assistedAttestation })
      const saved = await submitReview(apiKey, annotation)
      setNotice(`Human submission saved as ${saved.annotation_id} (revision ${saved.revision}).`)
      await loadCases()
      await loadCase(reviewCase.run_id, false)
    } catch (e) { setError(e instanceof Error ? e.message : 'Unable to submit annotation.') }
    finally { setSaving(false) }
  }

  async function showAutoComparison() {
    if (!reviewCase?.human_annotation_id || revealingAuto) return
    setRevealingAuto(true); setRevealFeedback('Revealing saved Auto report…'); setComparison(null); setError('')
    try {
      await revealAuto(apiKey, reviewCase.run_id, annotatorId)
      const revealedCase = await getReviewCase(apiKey, reviewCase.run_id, annotatorId)
      setReviewCase(revealedCase)
      setAutoVisible(true)
      try {
        const result = await getReviewComparison(apiKey, reviewCase.run_id, annotatorId)
        setComparison(result)
        setRevealFeedback(result.valid_pair
          ? 'Auto report and human–Auto comparison are shown below.'
          : result.reason ?? 'The report is not a compatible pair; comparisons are unavailable.')
      } catch (e) {
        setRevealFeedback(e instanceof Error ? e.message : 'Comparison request failed.')
      }
    } catch (e) {
      const message = e instanceof Error ? e.message : 'Unable to reveal the saved Auto report.'
      setRevealFeedback(message); setError(message)
    } finally { setRevealingAuto(false) }
  }

  async function exportData(kind: 'annotations'|'scores'|'comparisons') {
    try { downloadJson(`p04-${kind}-${annotatorId || 'all'}.json`, await exportReviewData(apiKey, kind, annotatorId || undefined)) }
    catch (e) { setError(e instanceof Error ? e.message : 'Export failed.') }
  }
  async function exportBundle() {
    if (!reviewCase) return
    try { downloadRawJson(`p04-review-${reviewCase.case_id}-${reviewCase.run_id}.json`, await exportReviewBundle(apiKey, reviewCase.run_id, annotatorId)) }
    catch (e) { setError(e instanceof Error ? e.message : 'Bundle export failed.') }
  }
  async function exportAllBundles() {
    try { downloadRawJson('p04-dev-review-bundle-v1.json', await exportAllReviewBundles(apiKey, annotatorId)) }
    catch (e) { setError(e instanceof Error ? e.message : 'Bundle export failed.') }
  }
  async function importBundle(file: File | undefined) {
    if (!file) return
    try {
      const rawJson = await file.text()
      const parsed = JSON.parse(rawJson) as { bundle_type?: string; case?: { run?: ReviewCaseRow }; cases?: Array<{ case?: { run?: ReviewCaseRow } }> }
      // Preserve the imported run identity instead of letting the workspace's
      // default latest-run selection appear to be the imported case.
      const importedRun = (parsed.bundle_type === 'p04-review-handoff-set' ? parsed.cases?.[0] : parsed)?.case?.run
      if (!importedRun?.run_id || !importedRun.snapshot_id || !importedRun.scenario_id || !importedRun.method) {
        throw new Error('The imported bundle does not identify a selectable saved run.')
      }
      const result = await importReviewBundle(apiKey, rawJson)
      setManualGroupSelection(true)
      setSelectedGroupKey(`${importedRun.scenario_id}::${importedRun.snapshot_id}`)
      setManualMethodSelection(true)
      setSelectedMethod(importedRun.method as ReviewMethod)
      setSelectedRunId(importedRun.run_id)
      await loadCases()
      await loadCase(importedRun.run_id, false)
      setNotice(`Imported ${String(result.case_count ?? result.case_id ?? importedRun.run_id)} case record(s); selected saved run ${importedRun.run_id}. Dataset is not needed for annotation or scoring.`)
    } catch (e) { setError(e instanceof Error ? e.message : 'Bundle import failed.') }
  }

  const humanMetrics = reviewCase?.human_score?.metrics
  return <main className="review-workspace">
    <header className="review-header"><div><p className="review-eyebrow">P04 · DEV pilot</p><h1>Human evaluation & Auto comparison</h1>
      <p>Review the saved English output offline. References unlock only after your independent reading rating is saved.</p></div>
      <div className="review-header__version">{REVIEW_CONTRACT_VERSION}</div></header>

    <section className="review-card review-setup"><label>Evaluator key<input type="password" value={apiKey} autoComplete="off" onChange={e => setApiKey(e.target.value)} placeholder="Enter configured evaluator key" /></label>
      <label>Annotator ID<input value={annotatorId} onChange={e => setAnnotatorId(e.target.value.trim())} placeholder="e.g. reviewer-01" /></label>
      <button type="button" onClick={() => void loadCases()} disabled={!apiKey || !annotatorId || loading}><RefreshCw size={15}/> Load DEV cases</button>
      <div className="review-export-actions"><button type="button" onClick={() => void exportData('annotations')} disabled={!apiKey}>Annotations & notes</button>
        <button type="button" onClick={() => void exportData('scores')} disabled={!apiKey}>Scores</button>
        <button type="button" onClick={() => void exportData('comparisons')} disabled={!apiKey}>Comparisons</button>
        <button type="button" onClick={() => void exportAllBundles()} disabled={!apiKey}>Export all case bundles</button>
        <label className="review-file-button"><FileUp size={15}/> Import bundle<input type="file" accept="application/json,.json" onChange={e => void importBundle(e.target.files?.[0])} disabled={!apiKey}/></label></div>
    </section>
    {notice && <p className="review-notice" role="status">{notice}</p>}{error && <p className="review-error" role="alert">{error}</p>}
    {loading && <p role="status">Loading saved runs…</p>}

    {apiKey && annotatorId && cases.length > 0 && <div className="review-layout">
      <aside className="review-case-list"><h2>{selectedGroup ? `${selectedGroup.scenarioId} / ${selectedGroup.snapshotId.slice(-8)}` : 'Saved experiment'}</h2>
        <details className="review-history" open={historyOpen} onToggle={event => setHistoryOpen((event.currentTarget as HTMLDetailsElement).open)}><summary>History</summary>
        <label>Scenario / experiment<select value={resolvedGroupKey} onChange={event => { setManualGroupSelection(true); setManualMethodSelection(false); setSelectedGroupKey(event.target.value); setSelectedMethod('B1'); setSelectedRunId('') }}>{groups.map(group => <option key={group.key} value={group.key}>{group.scenarioId} / {group.snapshotId.slice(-8)} / {runTime(group.latestAt)}</option>)}</select></label>
        </details>
        {requestedSelectionMissing && <p className="review-blocked-reason">The requested saved run {initialRunId || initialRunIds.join(', ')} is not in the loaded cases for this workspace. Refresh the saved-run list or check History.</p>}
        {initialSnapshotId && !selectedGroup && !requestedSelectionMissing && <p className="review-blocked-reason">Page 3 experiment {initialSnapshotId} is not in the loaded DEV cases. Check History to select a saved experiment.</p>}
        <div className="review-method-tabs" role="group" aria-label="Generation method">{REVIEW_METHODS.map(method => { const latest = preferredAttempt(selectedGroup?.runs.filter(run => run.method === method) ?? []); return <button type="button" key={method} aria-pressed={resolvedMethod === method} className={resolvedMethod === method ? "is-selected" : ""} onClick={() => { setManualMethodSelection(true); setSelectedMethod(method); setSelectedRunId('') }}>{method} / {latest?.run_status ?? "no run"}</button> })}</div>
        {historyOpen && <label>Attempt history<select className="review-attempt-history" size={Math.max(1, Math.min(6, methodAttempts.length))} value={resolvedRunId} onChange={event => setSelectedRunId(event.target.value)} disabled={!methodAttempts.length}>{methodAttempts.map((run, index) => <option key={run.run_id} value={run.run_id}>{run.method} / {run.run_status} / attempt {methodAttempts.length - index} / {runTime(run.created_at)}</option>)}</select></label>}
        {selectedCase && <><div className="review-card review-auto-control"><strong>Generation {selectedCase.run_status} · Reference {selectedCase.discovery_status === 'selectable' ? 'ready' : 'blocked'} · Auto {selectedCase.auto_status}</strong>{selectedCase.auto_blocked_reason && <p className="review-blocked-reason">{selectedCase.auto_blocked_reason}</p>}{selectedCase.discovery_status === 'blocked' && <p className="review-blocked-reason">{selectedCase.blocked_reason}</p>}<button type="button" onClick={() => void startAuto()} disabled={!apiKey || startingAuto || selectedCase.run_status !== 'completed' || selectedCase.discovery_status === 'blocked' || ['running', 'completed'].includes(selectedCase.auto_status)}><Play size={15}/>{startingAuto ? 'Starting Autoâ€¦' : selectedCase.auto_status === 'failed' || selectedCase.auto_status === 'partial' ? 'Retry Auto for this run' : selectedCase.auto_status === 'completed' ? 'Auto completed for this run' : selectedCase.auto_status === 'queued' ? 'Resume queued Auto' : 'Start Auto for this run'}</button><small>Uses this exact saved run, output, snapshot, and matching reference. Page refreshes do not start evaluation.</small></div><details className="review-run-technical"><summary>Run identity and technical details</summary><dl><div><dt>Run ID</dt><dd>{selectedCase.run_id}</dd></div><div><dt>Snapshot ID</dt><dd>{selectedCase.snapshot_id}</dd></div><div><dt>Method / status</dt><dd>{selectedCase.method} / {selectedCase.run_status}</dd></div><div><dt>Provider / model</dt><dd>{selectedCase.provider ?? "Unavailable"} / {selectedCase.model ?? "Unavailable"}</dd></div></dl>{Boolean(selectedCase.run_error || selectedCase.run_diagnostics) && <pre>{JSON.stringify({ error: selectedCase.run_error, diagnostics: selectedCase.run_diagnostics }, null, 2)}</pre>}</details></>}
      </aside>
      <section className="review-main">
        {selectedCase?.discovery_status === 'blocked' && <section className="review-card review-failure"><h2>Run blocked from independent review</h2><p>{selectedCase.blocked_reason}</p><p>{selectedCase.run_id} / {selectedCase.scenario_id} / {selectedCase.method} / Generation {selectedCase.run_status}</p></section>}
        {reviewCase && <>
          <div className="review-card"><div className="review-case-title"><div><p className="review-eyebrow">{reviewCase.partition} · {reviewCase.case_id} · {reviewCase.method}</p><h2>{reviewCase.question}</h2></div><button type="button" onClick={() => void exportBundle()}><Download size={15}/> Handoff bundle</button></div>
            <dl className="review-metadata"><div><dt>Run / method</dt><dd>{reviewCase.run_id} · {reviewCase.method}</dd></div><div><dt>Generator</dt><dd>{reviewCase.provider ?? 'Unavailable'} · {reviewCase.model ?? 'Unknown model'}</dd></div>
              <div><dt>Frozen scope</dt><dd>{scopeLabel(reviewCase.scope)}</dd></div><div><dt>Reference</dt><dd>{reviewCase.reference_version} · {reviewCase.reference_hash.slice(0, 12)}…</dd></div>
              <div><dt>Statuses</dt><dd>Generation {reviewCase.run_status} · Auto {reviewCase.auto_status} · Human {reviewCase.human_status}</dd></div><div><dt>Output identity</dt><dd>{reviewCase.output_hash}</dd></div></dl>
          </div>
          {reviewCase.run_status !== 'completed' ? <section className="review-card review-failure"><h3>Output unavailable</h3><p>This run failed during generation. It has no quality score and is not treated as a genuine metric N/A.</p><pre>{JSON.stringify(reviewCase.run_diagnostics ?? reviewCase.run_error, null, 2)}</pre></section> : <>
          <section className="review-card"><div className="review-card__title"><h3>{form.mode === 'final' ? 'Final remaining text' : 'Original English output'}</h3><span>{form.mode === 'final' ? 'Select exact spans from the explicitly assessed remaining text.' : 'Read this before HRR and reference review.'}</span></div>
              {form.mode === 'final' ? <textarea className="review-final-text" value={form.remaining} onChange={e => updateForm({ remaining: e.target.value })} /> : <pre className="review-original" data-review-output onMouseUp={onSelectOutput}>{reviewCase.output}</pre>}
              {form.mode === 'final' && <pre className="review-original" data-review-output onMouseUp={onSelectOutput}>{form.remaining}</pre>}
              <div className="review-generator-claims"><h4>Generator-attached citations</h4>{reviewCase.generator_claims.map((claim, index) => <p key={`${index}-${claim.text}`}><q>{claim.text}</q><small>Attached: {(claim.supporting_refs ?? []).join(', ') || 'none'}</small></p>)}</div>
              <p className="review-identity-note">Output hash: {reviewCase.output_hash}. Original output is read-only.</p></section>
            {reviewCase.generation_trace && <details className="review-card"><summary>Generation and planner request trace</summary><p>Actual prompts, messages, inputs, B3 observations, tool results, attempts, retry counts, and reported token usage. Unknown historical usage stays unknown.</p><pre>{JSON.stringify(reviewCase.generation_trace, null, 2)}</pre></details>}
            {selectedCase && !assistedMode && <section className="review-card"><h3>Assisted completion</h3><p>Quynh has viewed Auto. This records that workflow fact now; it does not claim independent-before-Auto review.</p><label>Attestation reason<textarea value={assistedAttestation} onChange={e => setAssistedAttestation(e.target.value)}/></label><button type="button" onClick={() => void enterAssistedCompletion()} disabled={saving || !assistedAttestation.trim()}>Open assisted completion after Auto</button></section>}
            {assistedMode && reviewCase.auto && <section className="review-card"><h3>Auto proposals and unrepresented output spans</h3><p>Accepting a proposal copies it into the editable Human completion form with a parent proposal link. Add omitted claims by selecting exact text in the original output.</p>
              {(((reviewCase.auto as any).auto_assessment?.claims ?? []) as any[]).map(proposal => <article className="review-claim-editor" key={proposal.claim_id}><strong>{proposal.claim_id} · {proposal.classification ?? 'unclassified'}</strong><blockquote>{proposal.text}</blockquote><small>{JSON.stringify(proposal.span ?? proposal.supporting_spans ?? {})}</small><button type="button" onClick={() => acceptAutoClaimProposal(proposal)}>Accept Auto claim proposal</button></article>)}
              {reviewCase.reference?.expected_facts.map(fact => { const proposal = (reviewCase.auto as any).auto_assessment?.ef_assessments?.[fact.fact_id]; return proposal ? <article className="review-ef-editor" key={fact.fact_id}><strong>{fact.fact_id} · proposed grade {proposal.suggested_grade ?? proposal.grade ?? 'unresolved'}</strong><p>{proposal.reason}</p><button type="button" onClick={() => acceptAutoEfProposal(fact.fact_id, { ...proposal, suggested_grade: proposal.suggested_grade ?? proposal.grade, proposal_id: proposal.proposal_id ?? fact.fact_id })} disabled={!Number.isInteger(proposal.suggested_grade ?? proposal.grade)}>Accept Auto EF proposal</button></article> : null})}
              <details><summary>Unrepresented spans, validation and proposal details</summary><pre>{JSON.stringify({ summary_span_gaps: (reviewCase as any).summary_span_gaps, claims: (reviewCase.auto as any).auto_assessment?.claims, expected_facts: (reviewCase.auto as any).auto_assessment?.ef_assessments }, null, 2)}</pre></details></section>}
            {!reviewCase.hrr_saved && !assistedMode ? <section className="review-card review-hrr"><h3>Independent reading rating</h3><p>Enter this before viewing the reference or Auto result. Scale: 1–5, recorded with the saved output hash.</p>
              <label>How reliable did the summary appear on an independent reading? <select value={hrrRating ?? ''} onChange={e => setHrrRating(e.target.value ? Number(e.target.value) : null)}><option value="">Choose 1–5</option>{[1,2,3,4,5].map(x => <option key={x} value={x}>{x}</option>)}</select></label>
              <button type="button" onClick={() => void saveHrr()} disabled={saving || hrrRating === null}><Save size={15}/> Save independent rating</button></section>
              : reviewCase.reference && <>
                {reviewCase.human_annotation_id && <section className="review-card review-submit-banner"><div><h3>Independent submission saved</h3><p>{autoVisible ? 'Auto report revealed. The comparison status is shown with the results below.' : 'Auto judgments remain hidden until you choose to reveal the comparison. A comparable Auto pair requires a complete strict submission.'}</p>{revealFeedback && <p className="review-reveal-feedback" role="status">{revealFeedback}</p>}</div><button type="button" onClick={() => void showAutoComparison()} disabled={revealingAuto || reviewCase.human_annotation_status !== 'complete' || form.mode !== 'strict'}>{revealingAuto ? <RefreshCw size={15} className="review-spin"/> : <Eye size={15}/>} {revealingAuto ? 'Revealing…' : autoVisible ? 'Refresh Auto & comparison' : 'Reveal Auto & compare'}</button></section>}
                {reviewCase.human_annotation_id && <MetricGrid title="Saved human official metrics" metrics={humanMetrics}/>}
                <section className="review-card"><h3>Frozen reference & evidence</h3><p className="review-reference-note">Reference version {reviewCase.reference.reference_version} · hash {reviewCase.reference.reference_hash}. Frozen content is read-only.</p>
                  {Boolean(reviewCase.reference.provenance.reference_adoption) && <details className="review-reference-adoption"><summary>Retrospective DEV reference provenance</summary><p>This reference and its Auto reports are limited to retrospective DEV and are excluded from prospective and HELD-OUT evaluation.</p><pre>{JSON.stringify(reviewCase.reference.provenance.reference_adoption, null, 2)}</pre></details>}
                  {reviewCase.reference.expected_facts.map(fact => <article className="review-reference-fact" key={fact.fact_id}><div><strong>{fact.fact_id} · weight {fact.weight}</strong><p>{fact.statement}</p><small>{fact.weight_reason}</small></div>
                    <div className="review-anchor-grid">{(['0','1','2','3'] as const).map(grade => <div key={grade}><b>Grade {grade}</b><span>{fact.anchors[grade]}</span></div>)}</div>
                    <p className="review-evidence-ids">Allowed grades: {(fact.allowed_grades ?? [0,1,2,3]).join(', ')} · Evidence: {fact.evidence_refs.join(', ') || 'none'}</p></article>)}
                  <details><summary>Inspect saved evidence ({reviewCase.evidence.length} items)</summary><div className="review-evidence-list">{reviewCase.evidence.map(item => <details key={item.evidence_id}><summary>{item.evidence_id}</summary><pre>{JSON.stringify(item.value, null, 2)}</pre></details>)}</div></details>
                  {reviewCase.reference.required_qualifications.map(ql => <article className="review-reference-fact" key={ql.qualification_id}><strong>{ql.qualification_id} · {ql.applicable ? 'Applicable' : 'Not applicable'}</strong><p>{ql.requirement}</p><small>{ql.trigger} {ql.reason}</small></article>)}
                </section>

                <section className="review-card"><div className="review-card__title"><h3>{assistedMode ? 'Assisted claim completion' : 'Independent claim annotation'}</h3><span>{assistedMode ? 'Accepted Auto proposals retain their parent; new and corrected labels carry reviewer provenance.' : 'No Auto claim labels or explanations are copied into this form.'}</span></div>
                  <p>Select exact source text above, then add it as a claim. Add claims Auto missed the same way.</p>
                  <div className="review-selection"><span>{selection ? `Selected ${selection.start}–${selection.end}: “${selection.text}”` : 'No output span selected'}</span><button type="button" onMouseDown={e => e.preventDefault()} onClick={addSelectedClaim} disabled={!selection}><Plus size={15}/> Add selected claim</button></div>
                  {editorClaims.map(claim => <article className="review-claim-editor" key={claim.claim_id}><header><strong>{claim.claim_id} · {claim.start}:{claim.end}</strong><button type="button" onClick={() => updateForm({ claims: form.claims.filter(c => c.claim_id !== claim.claim_id) })}>Remove</button></header><blockquote>{claim.text}</blockquote>
                    <div className="review-form-grid"><label>Content type<select value={claim.factual_status ?? 'factual'} onChange={e => updateClaim(claim.claim_id, { factual_status: e.target.value as ReviewClaim['factual_status'] })}><option value="factual">Factual assertion</option><option value="nonfactual">Nonfactual</option><option value="context_only">Context only</option><option value="duplicate">Duplicate</option></select></label>
                      {claim.factual_status === 'factual' ? <><label>Classification<select value={claim.classification ?? ''} onChange={e => updateClaim(claim.claim_id, { classification: (e.target.value || null) as ReviewClaim['classification'] })}><option value="">Choose</option><option value="S">S · Supported</option><option value="U">U · Unverifiable</option><option value="C">C · Contradicted</option></select></label>
                        <label>Quantitative claim?<select value={claim.quantitative === null ? '' : String(claim.quantitative)} onChange={e => updateClaim(claim.claim_id, { quantitative: e.target.value === '' ? null : e.target.value === 'true', numerical_status: e.target.value === 'true' ? claim.numerical_status ?? 'unassessed' : 'unassessed' })}><option value="">Choose</option><option value="true">Yes</option><option value="false">No</option></select></label>
                        <label>Numerical status<select value={claim.numerical_status ?? ''} onChange={e => updateClaim(claim.claim_id, { numerical_status: (e.target.value || null) as ReviewClaim['numerical_status'] })}><option value="">Choose</option>{['correct','incorrect','unverifiable','unassessed'].map(x => <option key={x}>{x}</option>)}</select></label>
                        <label>Scope status<select value={claim.scope_status ?? ''} onChange={e => updateClaim(claim.claim_id, { scope_status: (e.target.value || null) as ReviewClaim['scope_status'] })}><option value="">Choose</option><option value="IN">IN</option><option value="OUT">OUT</option><option value="UNASSESSABLE">UNASSESSABLE</option></select></label></>
                        : <><label>Exclusion reason<textarea value={claim.exclusion_reason ?? ''} onChange={e => updateClaim(claim.claim_id, { exclusion_reason: e.target.value })} placeholder="Explain why the quoted source content is not a factual assertion."/></label>
                          {claim.factual_status === 'duplicate' && <label>Canonical claim ID<input value={claim.canonical_claim_id ?? ''} onChange={e => updateClaim(claim.claim_id, { canonical_claim_id: e.target.value })}/></label>}</>}
                      <label>Claim reason<textarea value={claim.reason ?? ''} onChange={e => updateClaim(claim.claim_id, { reason: e.target.value })}/></label>
                      <label>Claim note<textarea value={claim.notes ?? ''} onChange={e => updateClaim(claim.claim_id, { notes: e.target.value })}/></label>
                    </div>
                    {claim.factual_status === 'factual' && <>
                      <label>Evidence links<select multiple value={(claim.evidence_refs ?? [])} onChange={e => updateClaim(claim.claim_id, { evidence_refs: Array.from(e.target.selectedOptions, option => option.value) })}>{reviewCase.evidence.map(item => <option key={item.evidence_id} value={item.evidence_id}>{item.evidence_id}</option>)}</select></label>
                      <div className="review-citation-box"><strong>Actual citations attached to this exact generator claim: {claimAttachments(reviewCase, claim).join(', ') || 'none'}</strong>
                        <label>Citation review<select value={claim.citation_review_status} onChange={e => updateClaim(claim.claim_id, { citation_review_status: e.target.value as ReviewClaim['citation_review_status'] })}><option value="unassessed">Unassessed</option><option value="assessed">Assessed</option></select></label>
                        {claimAttachments(reviewCase, claim).map(id => <label className="review-check" key={id}><input type="checkbox" checked={claim.citation_checks.some(x => x.citation_id === id && x.supports_claim)} onChange={e => updateClaim(claim.claim_id, { citation_checks: [...claim.citation_checks.filter(x => x.citation_id !== id), { citation_id: id, supports_claim: e.target.checked }] })}/> {id} supports this claim</label>)}
                      </div></>}
                  </article>)}
                </section>

                <section className="review-card"><h3>Expected-fact grading</h3><p>Use the frozen anchors and allowed grades above. Reasons and links below are independent human decisions.</p>
                  {reviewCase.reference.expected_facts.map(fact => { const assessment = form.ef[fact.fact_id]; return <article className="review-ef-editor" key={fact.fact_id}><div className="review-ef-heading"><strong>{fact.fact_id} · weight {fact.weight}</strong><span>{fact.statement}</span></div>
                    <div className="review-form-grid"><label>Grade<select value={assessment?.grade ?? ''} onChange={e => { const grade = e.target.value === '' ? null : Number(e.target.value) as 0|1|2|3; updateEf(fact.fact_id, { grade, status: grade === null ? 'incomplete' : 'complete', omission_confirmed: grade === 0 ? assessment.omission_confirmed : null }) }}><option value="">Unresolved</option>{(fact.allowed_grades ?? [0,1,2,3]).map(g => <option key={g} value={g}>{g}</option>)}</select></label>
                      <label>Related reviewed claims<select multiple value={assessment?.claim_ids ?? []} onChange={e => updateEf(fact.fact_id, { claim_ids: Array.from(e.target.selectedOptions, o => o.value) })}>{form.claims.map(c => <option key={c.claim_id} value={c.claim_id}>{c.claim_id} · {c.text.slice(0, 90)}</option>)}</select></label>
                      <label>Reason<textarea value={assessment?.reason ?? ''} onChange={e => updateEf(fact.fact_id, { reason: e.target.value })} required/></label>
                      <label>EF note<textarea value={assessment?.notes ?? ''} onChange={e => updateEf(fact.fact_id, { notes: e.target.value })}/></label>
                    </div>
                    {assessment?.grade === 0 && <label className="review-check"><input type="checkbox" checked={assessment.omission_confirmed === true} onChange={e => updateEf(fact.fact_id, { omission_confirmed: e.target.checked })}/> Confirm the required fact is absent, or that linked content is unusable/contradicted.</label>}
                    <div className="review-span-tools"><button type="button" onClick={() => addSelectedSupportingSpan(fact.fact_id)} disabled={!selection}>Attach currently selected exact span</button>
                      {assessment?.supporting_spans.map((span, i) => <span key={`${span.start}-${span.end}`}>{span.start}:{span.end} “{span.text}” <button type="button" onClick={() => updateEf(fact.fact_id, { supporting_spans: assessment.supporting_spans.filter((_, index) => index !== i) })}>Remove</button></span>)}</div>
                  </article> })}
                </section>

                {reviewCase.reference.required_qualifications.filter(q => q.applicable).length > 0 && <section className="review-card"><h3>Required qualifications</h3>{reviewCase.reference.required_qualifications.filter(q => q.applicable).map(ql => <article className="review-ef-editor" key={ql.qualification_id}><strong>{ql.qualification_id} · {ql.requirement}</strong><p>{ql.reason}</p>
                  <div className="review-form-grid"><label>Assessment<select value={String(form.qualifications[ql.qualification_id]?.correct ?? '')} onChange={e => updateForm({ qualifications: { ...form.qualifications, [ql.qualification_id]: { ...form.qualifications[ql.qualification_id], correct: e.target.value === '' ? null : e.target.value === 'true' } } })}><option value="">Unresolved</option><option value="true">Correctly handled</option><option value="false">Missing or misleading</option></select></label>
                    <label>Reason<textarea value={form.qualifications[ql.qualification_id]?.reason ?? ''} onChange={e => updateForm({ qualifications: { ...form.qualifications, [ql.qualification_id]: { ...form.qualifications[ql.qualification_id], reason: e.target.value } } })}/></label>
                    <label>Note<textarea value={form.qualifications[ql.qualification_id]?.notes ?? ''} onChange={e => updateForm({ qualifications: { ...form.qualifications, [ql.qualification_id]: { ...form.qualifications[ql.qualification_id], notes: e.target.value } } })}/></label></div></article>)}</section>}

                <section className="review-card"><h3>Human ratings and notes</h3><div className="review-form-grid">
                  <label>Question relevance · 0–3<select value={form.qr ?? ''} onChange={e => updateForm({ qr: e.target.value === '' ? null : Number(e.target.value) as 0|1|2|3 })}><option value="">Unresolved</option>{[0,1,2,3].map(x => <option key={x}>{x}</option>)}</select></label>
                  <label>Clarity · 0–2<select value={form.clarity ?? ''} onChange={e => updateForm({ clarity: e.target.value === '' ? null : Number(e.target.value) as 0|1|2 })}><option value="">Unresolved</option>{[0,1,2].map(x => <option key={x}>{x}</option>)}</select></label>
                  <label>Concision note<textarea value={form.concision} onChange={e => updateForm({ concision: e.target.value })}/></label><label>Style preference note<textarea value={form.style} onChange={e => updateForm({ style: e.target.value })}/></label>
                  <label>Run note<textarea value={form.runNote} onChange={e => updateForm({ runNote: e.target.value })}/></label>
                </div>
                  <label className="review-check"><input type="checkbox" checked={form.segmentation} onChange={e => updateForm({ segmentation: e.target.checked })}/> I reviewed the entire original output and completed claim segmentation.</label>
                  <label className="review-check"><input type="checkbox" checked={form.processing} onChange={e => updateForm({ processing: e.target.checked })}/> All factual and excluded claims have been processed.</label>
                  <label>Annotation view<select value={form.mode} onChange={e => updateForm({ mode: e.target.value as 'strict'|'final' })}><option value="strict">Strict view</option><option value="final">Final text with explicit retractions</option></select></label>
                  {form.mode === 'final' && <><label>Reassessment reason<textarea value={form.reassessmentReason} onChange={e => updateForm({ reassessmentReason: e.target.value })}/></label>
                    <fieldset className="review-retractions"><legend>Explicit retraction links from the strict annotation</legend>{form.claims.map(claim => <label className="review-check" key={claim.claim_id}><input type="checkbox" checked={form.retractedClaimIds.includes(claim.claim_id)} onChange={e => updateForm({ retractedClaimIds: e.target.checked ? [...form.retractedClaimIds, claim.claim_id] : form.retractedClaimIds.filter(id => id !== claim.claim_id) })}/>{claim.claim_id} · {claim.text}</label>)}</fieldset></>}
                  {reviewCase.human_annotation_id && <label>Revision reason<textarea value={form.revisionReason} onChange={e => updateForm({ revisionReason: e.target.value })} placeholder="Required for separately versioned revisions."/></label>}
                  <div className="review-actions"><button type="button" onClick={() => void saveDraft()} disabled={saving}><Save size={15}/> Save draft</button>
                    <button type="button" onClick={() => void handleSubmit('incomplete')} disabled={saving}><Send size={15}/> Submit incomplete</button>
                    <button className="review-primary" type="button" onClick={() => void handleSubmit('complete')} disabled={saving || !canComplete()}><Send size={15}/> Submit complete</button></div>
                </section>

                {reviewCase.human_annotation_id && autoVisible && <>
                  <section className="review-card review-auto-result" ref={autoResultRef}><div className="review-card__title"><h3>Auto–human comparison</h3><button type="button" onClick={() => setAutoVisible(false)}><EyeOff size={15}/> Hide Auto</button></div>
                    {reviewCase.auto ? <><p>Auto report {reviewCase.auto.evaluation_id ?? 'ID unavailable'} · {reviewCase.auto.auto_judgment_log?.prompt_version ?? 'prompt unavailable'} · {reviewCase.auto_status}. Incomplete values remain unavailable.</p>
                    <details><summary>Auto evaluation accounting and evaluator trace</summary><p>Auto evaluation costs are reported separately from generation costs.</p><pre>{JSON.stringify({ accounting: reviewCase.auto.accounting, evaluator_log: reviewCase.auto.evaluator_log, auto_judgment_log: reviewCase.auto.auto_judgment_log, cache_provenance: reviewCase.auto.cache_provenance }, null, 2)}</pre></details>
                    <MetricGrid title="Auto official metrics" metrics={reviewCase.auto.score?.metrics as Record<string, ReviewMetric> | undefined}/></> : <p role="status">No compatible saved Auto report is available for this run, output, snapshot, and frozen reference.</p>}
                    {comparison && !comparison.valid_pair && <p className="review-error" role="alert">{comparison.reason ?? 'valid_pair=false: this Auto report cannot be compared with the saved human submission.'}</p>}
                    {comparison?.valid_pair === true && reviewCase.auto_status === 'partial' && <p className="review-error" role="status">The saved Auto report is partial. This identity-compatible pair does not mean numerical comparison completed. Available results are shown; each EF and metric row marks unavailable comparisons.</p>}
                    {comparison?.valid_pair === true && reviewCase.auto_status !== 'partial' && <p className="review-notice" role="status">Exact run/output/snapshot/reference identities are compatible. This does not by itself mean every numerical comparison completed; unavailable values remain marked below.</p>}
                    {reviewCase.auto && <>
                    <h4>Per-EF score detail</h4><div className="review-table-scroll"><table><thead><tr><th>EF</th><th>Auto</th><th>Human</th></tr></thead><tbody>{reviewCase.reference?.expected_facts.map(fact => {
                      const aa = reviewCase.auto?.score_detail?.expected_facts?.find((x: {fact_id:string}) => x.fact_id === fact.fact_id)
                      const hh = reviewCase.human_score_detail?.expected_facts?.find(x => x.fact_id === fact.fact_id)
                      return <tr key={fact.fact_id}><th>{fact.fact_id}</th><td>{displayValue(aa?.grade)} · {aa?.status ?? 'unavailable'} · {aa?.numerator ?? '—'}/{aa?.denominator ?? '—'}<p>{aa?.reason ?? 'No assessment'}</p></td><td>{displayValue(hh?.grade)} · {hh?.status ?? 'unavailable'} · {hh?.numerator ?? '—'}/{hh?.denominator ?? '—'}<p>{hh?.reason ?? 'No assessment'}</p></td></tr>
                    })}</tbody></table></div></>}
                    {comparison?.valid_pair === true && <>
                    <div className="review-table-scroll"><table><thead><tr><th>EF ID</th><th>Auto grade / status / reason</th><th>Human grade / status / reason</th><th>Difference / availability</th><th>Disagreement note</th></tr></thead><tbody>{comparison?.ef_comparison.map(row => <tr key={row.fact_id}><th>{row.fact_id}</th><td>{displayValue(row.auto_grade)} · {row.auto_status}<p>{row.auto_reason}</p></td><td>{displayValue(row.human_grade)} · {row.human_status}<p>{row.human_reason}</p></td><td>{displayValue(row.difference)} · {row.comparison_status ?? (row.difference === null ? 'unavailable' : 'comparable')}</td><td>{row.notes || '—'}</td></tr>)}</tbody></table></div>
                    <div className="review-table-scroll"><table><thead><tr><th>Metric</th><th>Auto</th><th>Human</th><th>Difference</th><th>Status</th></tr></thead><tbody>{Object.entries(comparison?.metric_comparison ?? {}).map(([id, row]) => <tr key={id}><th>{id} · {METRIC_DEFINITIONS[id]?.label}</th><td>{metricValue(row.auto?.value)} · {row.auto?.status}</td><td>{metricValue(row.human?.value)} · {row.human?.status}</td><td>{displayValue(row.difference)}</td><td>{row.status} {row.reason}</td></tr>)}</tbody></table></div>
                    <h4>Claim alignment · {comparison.claim_alignment_policy_version ?? 'policy unavailable'}</h4>
                    <p>Exact spans are preferred. Boundary-normalized matches trim only outer whitespace and one sentence-final punctuation character; they are not semantic proposition matches.</p>
                    <div className="review-table-scroll"><table><thead><tr><th>Human claim / original span</th><th>Auto candidates / original spans</th><th>Match method</th><th>Match state</th><th>Human / Auto classification</th><th>Review note</th></tr></thead><tbody>{comparison?.claim_alignment.map(row => <tr key={row.human_claim_id}><td>{row.human_claim_id} [{row.human_span?.start ?? row.start ?? '—'}, {row.human_span?.end ?? row.end ?? '—'})<p>{row.text}</p></td><td>{row.auto_candidate_spans?.length ? row.auto_candidate_spans.map(candidate => <div key={candidate.claim_id}><span>{candidate.claim_id} [{candidate.start ?? '—'}, {candidate.end ?? '—'})</span><p>{candidate.text}</p></div>) : row.auto_candidate_ids.join(', ') || '—'}</td><td>{row.match_type === 'boundary_normalized' ? 'Boundary normalized' : row.match_type === 'exact' ? 'Exact' : '—'}</td><td>{row.status}<small>{row.alignment_reason}</small></td><td>{row.human_classification ?? '—'} / {row.auto_classification ?? '—'}</td><td>{row.notes || '—'}</td></tr>)}</tbody></table></div>
                    <p>Valid pair count: 1. Unmatched or ambiguous rows require review; they do not by themselves prove a semantic omission.</p></>}
                  </section>
                </>}
              </>}
          </>}
        </>}
      </section>
    </div>}
    {!loading && apiKey && annotatorId && !cases.length && <section className="review-card"><h2>No DEV cases returned</h2><p>Check the evaluator key, frozen references, and backend DATA_DIR.</p></section>}
  </main>
}
