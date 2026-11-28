import type { EvaluatorConfiguration, GeneratorConfiguration } from '../../../shared/types/evaluation.types'

type Props = { generator: GeneratorConfiguration; evaluator: EvaluatorConfiguration }

export default function EvaluationStrategy({ generator, evaluator }: Props) {
  return <section className="evaluation__card" aria-labelledby="strategy-title">
    <h2 id="strategy-title">Evaluation strategy and experimental roles</h2>
    <dl className="evaluation__details">
      <div><dt>Deterministic checks</dt><dd>{evaluator.deterministicChecks} — numerical/reference-value checks, zero-denominator rules, scope/period checks, and automatically verifiable traceability IDs.</dd></div>
      <div><dt>Human rubric</dt><dd>{evaluator.humanRubric} — semantic claim correctness, unsupported explanations, and qualification adequacy.</dd></div>
      <div><dt>LLM judge</dt><dd>Optional / {evaluator.llmJudge.model ? 'configured' : 'not configured'} — assistance only, not factual ground truth.</dd></div>
    </dl>
    <dl className="evaluation__metadata">
      <div><dt>Generator model</dt><dd>{generator.model ?? 'Not configured'}</dd></div>
      <div><dt>Generator prompt version</dt><dd>{generator.promptVersion ?? 'Not configured'}</dd></div>
      <div><dt>Evaluator / judge model</dt><dd>{evaluator.llmJudge.model ?? 'Not configured'}</dd></div>
      <div><dt>Judge prompt version</dt><dd>{evaluator.llmJudge.promptVersion ?? 'Not configured'}</dd></div>
    </dl>
    <p className="evaluation__note">Generation and optional judging use separate configurations and would require separate calls. Neither role is configured in this frontend prototype.</p>
    <p className="evaluation__note">Future LLM-assisted review may suggest annotations, but human reviewers can accept or override them.</p>
  </section>
}
