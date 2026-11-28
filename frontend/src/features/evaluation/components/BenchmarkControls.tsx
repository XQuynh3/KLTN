import { generationModes } from '../../../shared/types/generation.types'

export default function BenchmarkControls({ onPrepare }: { onPrepare: () => void }) {
  return <section className="evaluation__card" aria-labelledby="benchmark-controls-title">
    <h2 id="benchmark-controls-title">Prepare all four methods from the same evidence</h2>
    <ul className="evaluation__grid">{generationModes.map((method) => <li key={method.id}><strong>{method.id} — {method.label}</strong><p className="evaluation__note">{method.description}</p></li>)}</ul>
    <div className="evaluation__actions">
      <p className="evaluation__note">All methods use the current analysis, represented according to the research design. Preparation creates inputs only. No model call or scoring is performed.</p>
      <button className="evaluation__primary" type="button" onClick={onPrepare}>Prepare All Methods</button>
    </div>
  </section>
}
