import { demoScenarios } from '../demoScenarios'
import type { DemoScenario } from '../types/evaluation.types'

type Props = { scenario: DemoScenario; onChange: (scenario: DemoScenario) => void }

export default function ScenarioSelector({ scenario, onChange }: Props) {
  return <section className="evaluation__card" aria-labelledby="scenario-title">
    <h2 id="scenario-title">Scenario selection</h2>
    <p className="evaluation__note">Frontend demo scenarios — 4 illustrative cases from the planned 40-scenario study. Not final reference values.</p>
    <label className="evaluation__select-label" htmlFor="evaluation-scenario">Frontend demo scenario</label>
    <select id="evaluation-scenario" value={scenario.id} onChange={(event) => {
      const selected = demoScenarios.find((item) => item.id === event.target.value)
      if (selected) onChange(selected)
    }}>
      {demoScenarios.map((item) => <option key={item.id} value={item.id}>{item.id} — {item.name}</option>)}
    </select>
    <p className="evaluation__description">{scenario.description}</p>
  </section>
}
