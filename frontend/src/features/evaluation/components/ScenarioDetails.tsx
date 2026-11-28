import type { DemoScenario } from '../types/evaluation.types'

export default function ScenarioDetails({ scenario }: { scenario: DemoScenario }) {
  return <section className="evaluation__card" aria-labelledby="details-title">
    <h2 id="details-title">Scenario details <span className="evaluation__badge">Frontend demo</span></h2>
    <dl className="evaluation__details">
      <div><dt>Scenario ID / category</dt><dd>{scenario.id} / {scenario.category}</dd></div>
      <div><dt>Report scope</dt><dd>{scenario.scope}</dd></div>
      <div><dt>Reporting condition</dt><dd>{scenario.condition}</dd></div>
    </dl>
    <div className="evaluation__grid">
      <div><h3>Required qualifications</h3><ul>{scenario.qualifications.map((text) => <li key={text}>{text}</li>)}</ul></div>
      <div><h3>Unsupported statements to flag</h3><p className="evaluation__note">Illustrative examples, not generated output.</p><ul>{scenario.unsupported.map((text) => <li key={text}>{text}</li>)}</ul></div>
    </div>
  </section>
}
