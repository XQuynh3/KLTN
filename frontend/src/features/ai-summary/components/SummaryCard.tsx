import { generationModes, type SummaryRun } from '../../../shared/types/generation.types'

export default function SummaryCard({ run }: { run: SummaryRun | null }) {
  const method = generationModes.find((item) => item.id === run?.mode)
  return <section className="ai-summary__card" aria-labelledby="summary-title">
    <div className="ai-summary__section-heading"><h2 id="summary-title">Generated summary</h2><span className="ai-summary__badge">{run?.outputStatus ?? 'Awaiting preview'}</span></div>
    <div className="ai-summary__summary-body" role="status">
      {run ? <><p><strong>Latest output: {method?.id} — {method?.label}</strong></p><p>{run.generatedText}</p></> : <p>Select a mode and choose Generate Summary to display a fixed frontend demo narrative.</p>}
    </div>
    <dl className="ai-summary__metadata">
      <div><dt>Run ID</dt><dd>{run?.id ?? 'Awaiting preview'}</dd></div>
      <div><dt>Model</dt><dd>{run?.metadata?.model ?? 'not configured'}</dd></div>
      <div><dt>Report / evidence</dt><dd>{run ? `${run.reportId} / ${run.evidenceId}` : 'Awaiting preview'}</dd></div>
      <div><dt>Prompt version</dt><dd>{run?.metadata?.promptVersion ?? 'Not configured'}</dd></div>
      <div><dt>Evidence references</dt><dd>{run?.evidenceReferences.join(', ') || 'None'}</dd></div>
      <div><dt>Output source</dt><dd>{run?.metadata?.source ?? 'Awaiting preview'}</dd></div>
    </dl>
    <p className="ai-summary__note">The latest output retains its original mode until Generate Summary is clicked again.</p>
  </section>
}
