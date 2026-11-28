import { Sparkles } from 'lucide-react'
import { generationModes, type GenerationMode } from '../../../shared/types/generation.types'

type GenerationControlsProps = {
  mode: GenerationMode
  onModeChange: (mode: GenerationMode) => void
  onGenerate: () => void
}

function GenerationControls({ mode, onModeChange, onGenerate }: GenerationControlsProps) {
  return (
    <section className="ai-summary__card" aria-labelledby="generation-title">
      <h2 id="generation-title">Summary configuration</h2>
      <fieldset className="ai-summary__modes">
        <legend>Generation mode</legend>
        <div className="ai-summary__mode-grid">
          {generationModes.map((option) => (
            <label key={option.id} className={`ai-summary__mode ${mode === option.id ? 'ai-summary__mode--selected' : ''}`}>
              <input type="radio" name="generation-mode" value={option.id} checked={mode === option.id} onChange={() => onModeChange(option.id)} />
              <span><strong>{option.id} — {option.label}</strong><small>{option.description}</small></span>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="ai-summary__generate-row">
        <p className="ai-summary__note">Modes describe input formats. No quality ranking or experiment results are implied.</p>
        <button type="button" className="ai-summary__primary" onClick={onGenerate}><Sparkles size={17} aria-hidden="true" /> Generate Summary</button>
      </div>
    </section>
  )
}

export default GenerationControls
