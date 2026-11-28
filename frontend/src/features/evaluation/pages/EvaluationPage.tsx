import { useState } from 'react'

import {
  getEvaluationWorkspace,
  runBenchmark,
  saveEvaluationAnnotations,
} from '../../../api/backend'

import type {
  AnnotationTarget,
  BenchmarkResponse,
  EvaluationWorkspaceResponse,
  SummaryMethod,
} from '../../../api/backend'

import type { AnalyticalEvidence } from '../../../shared/types/analytics.types'
import type { SummaryRun } from '../../../shared/types/generation.types'

import './EvaluationPage.css'

type EvaluationPageProps = {
  evidence: AnalyticalEvidence | null
  summaryRun: SummaryRun | null
  onGoToAnalytics?: () => void
}

const methods: SummaryMethod[] = [
  'B1',
  'B2',
  'B3',
  'M1',
]

function claimId(index: number) {
  return `CLM${String(index + 1).padStart(2, '0')}`
}

function EvaluationPage({
  onGoToAnalytics,
}: EvaluationPageProps) {
  const [benchmark, setBenchmark] =
    useState<BenchmarkResponse | null>(null)

  const [workspace, setWorkspace] =
    useState<EvaluationWorkspaceResponse | null>(null)

  const [method, setMethod] =
    useState<SummaryMethod>('B1')

  const [labels, setLabels] =
    useState<Record<string, string>>({})

  const [running, setRunning] =
    useState(false)

  const [saving, setSaving] =
    useState(false)

  const [error, setError] =
    useState('')

  const [message, setMessage] =
    useState('')

  const snapshotId = (() => {
    try {
      return localStorage.getItem(
        'retail-snapshot-id',
      )
    } catch {
      return null
    }
  })()

  const selectedRun =
    benchmark?.runs.find(
      item => item.method === method,
    ) ?? null

  function updateLabel(
    key: string,
    value: string,
  ) {
    setLabels(current => ({
      ...current,
      [key]: value,
    }))
  }

  async function handleRunBenchmark() {
    if (!snapshotId) {
      setError(
        'No analytical snapshot is available. Run Analytics first.',
      )
      return
    }

    setRunning(true)
    setError('')
    setMessage('')
    setLabels({})

    try {
      const result =
        await runBenchmark(snapshotId)

      setBenchmark(result)

      const evaluation =
        await getEvaluationWorkspace(
          result.benchmark_run_id,
        )

      setWorkspace(evaluation)

      try {
        localStorage.setItem(
          'retail-benchmark-run-id',
          result.benchmark_run_id,
        )
      } catch {
        // Page remains usable without local storage.
      }

      setMessage(
        `Benchmark generated successfully: ${result.benchmark_run_id}`,
      )
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : 'Unable to run benchmark.',
      )
    } finally {
      setRunning(false)
    }
  }

  async function handleSaveAnnotations() {
    if (!benchmark || !workspace) {
      setError(
        'Run the benchmark before saving annotations.',
      )
      return
    }

    const annotations: AnnotationTarget[] = []

    selectedRun?.claims.forEach(
      (_claim, index) => {
        const id = claimId(index)

        const classification =
          labels[`claim:${id}`]

        if (classification) {
          annotations.push({
            target_type: 'claim',
            target_id: id,
            label: classification,
            note: null,
          })
        }

        const traceability =
          labels[`traceability:${id}`]

        if (traceability) {
          annotations.push({
            target_type: 'traceability',
            target_id: id,
            label: traceability,
            note: null,
          })
        }
      },
    )

    workspace.evaluation_reference
      .expected_facts
      .forEach(fact => {
        const label =
          labels[
            `expected_fact:${fact.fact_id}`
          ]

        if (label) {
          annotations.push({
            target_type: 'expected_fact',
            target_id: fact.fact_id,
            label,
            note: null,
          })
        }
      })

    workspace.evaluation_reference
      .required_qualifications
      .forEach(qualification => {
        const label =
          labels[
            `required_qualification:${qualification.qualification_id}`
          ]

        if (label) {
          annotations.push({
            target_type:
              'required_qualification',
            target_id:
              qualification.qualification_id,
            label,
            note: null,
          })
        }
      })

    if (annotations.length === 0) {
      setError(
        'Select at least one annotation label before saving.',
      )
      return
    }

    setSaving(true)
    setError('')
    setMessage('')

    try {
      const saved =
        await saveEvaluationAnnotations({
          benchmark_run_id:
            benchmark.benchmark_run_id,
          method,
          annotations,
        })

      const refreshed =
        await getEvaluationWorkspace(
          benchmark.benchmark_run_id,
        )

      setWorkspace(refreshed)

      setMessage(
        `Annotation saved: ${saved.annotation_id} (${saved.count} labels)`,
      )
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : 'Unable to save annotations.',
      )
    } finally {
      setSaving(false)
    }
  }

  if (!snapshotId) {
    return (
      <section
        className="evaluation"
        aria-labelledby="evaluation-title"
      >
        <header className="evaluation__header">
          <h1 id="evaluation-title">
            4. Evaluation
          </h1>

          <p>
            Evaluate B1/B2/B3/M1 outputs
            generated from one frozen
            AnalyticalSnapshot.
          </p>
        </header>

        <div
          className="evaluation__card"
          role="status"
        >
          <h2>
            Run Analytics first
          </h2>

          <p>
            Page 4 requires a frozen
            snapshot_id from Page 2.
          </p>

          <button
            className="evaluation__primary"
            type="button"
            onClick={onGoToAnalytics}
            disabled={!onGoToAnalytics}
          >
            Go to Analytics
          </button>
        </div>
      </section>
    )
  }

  return (
    <section
      className="evaluation"
      aria-labelledby="evaluation-title"
    >
      <header className="evaluation__header">
        <h1 id="evaluation-title">
          4. Evaluation
        </h1>

        <p>
          Run B1/B2/B3/M1 against the same
          frozen analytical snapshot and
          record human reliability annotations.
        </p>
      </header>

      <section className="evaluation__card">
        <h2>
          Benchmark
        </h2>

        <dl className="evaluation__details">
          <div>
            <dt>Snapshot</dt>
            <dd>{snapshotId}</dd>
          </div>

          <div>
            <dt>Benchmark run</dt>
            <dd>
              {benchmark?.benchmark_run_id ??
                'Not generated'}
            </dd>
          </div>

          <div>
            <dt>Status</dt>
            <dd>
              {benchmark
                ? 'Backend benchmark ready'
                : 'Awaiting benchmark'}
            </dd>
          </div>
        </dl>

        <button
          className="evaluation__primary"
          type="button"
          onClick={() => {
            if (!running) {
              void handleRunBenchmark()
            }
          }}
          disabled={running}
        >
          {running
            ? 'Running B1/B2/B3/M1...'
            : 'Run Benchmark'}
        </button>

        {error && (
          <p
            className="error-message"
            role="alert"
          >
            {error}
          </p>
        )}

        {message && (
          <p role="status">
            {message}
          </p>
        )}
      </section>

      {benchmark && (
        <section className="evaluation__card">
          <h2>
            Generated Benchmark Outputs
          </h2>

          <div
            className="evaluation__review-methods"
            role="group"
            aria-label="Benchmark method"
          >
            {methods.map(option => (
              <button
                key={option}
                type="button"
                aria-pressed={
                  method === option
                }
                onClick={() => {
                  setMethod(option)
                  setLabels({})
                  setError('')
                  setMessage('')
                }}
              >
                {option}
              </button>
            ))}
          </div>

          {selectedRun && (
            <>
              <dl className="evaluation__details">
                <div>
                  <dt>Run ID</dt>
                  <dd>
                    {selectedRun.run_id}
                  </dd>
                </div>

                <div>
                  <dt>Provider</dt>
                  <dd>
                    {selectedRun.provider}
                  </dd>
                </div>

                <div>
                  <dt>Model</dt>
                  <dd>
                    {selectedRun.model}
                  </dd>
                </div>

                <div>
                  <dt>Prompt version</dt>
                  <dd>
                    {
                      selectedRun.prompt_version
                    }
                  </dd>
                </div>
              </dl>

              <div className="evaluation__placeholder">
                <h3>
                  {method} generated summary
                </h3>

                <p>
                  {selectedRun.summary}
                </p>
              </div>
            </>
          )}
        </section>
      )}

      {selectedRun && workspace && (
        <section className="evaluation__card">
          <h2>
            Human Annotation — {method}
          </h2>

          <p className="evaluation__note">
            Labels are saved to the backend.
            Metrics remain pending until the
            evaluation formula is frozen.
          </p>

          <fieldset className="evaluation__annotation-block">
            <legend>
              Claim correctness
            </legend>

            {selectedRun.claims.map(
              (claim, index) => {
                const id = claimId(index)

                return (
                  <div
                    className="evaluation__review-item"
                    key={id}
                  >
                    <h3>{id}</h3>

                    <p>{claim.text}</p>

                    <p className="evaluation__note">
                      Supporting refs:{' '}
                      {claim.supporting_refs
                        .join(', ') || 'None'}
                    </p>

                    <label>
                      Classification
                      <select
                        value={
                          labels[
                            `claim:${id}`
                          ] ?? ''
                        }
                        onChange={event =>
                          updateLabel(
                            `claim:${id}`,
                            event.target.value,
                          )
                        }
                      >
                        <option value="">
                          Not reviewed
                        </option>

                        <option value="supported">
                          Supported
                        </option>

                        <option value="incorrect">
                          Incorrect
                        </option>

                        <option value="unsupported">
                          Unsupported
                        </option>

                        <option value="not_verifiable">
                          Not verifiable
                        </option>
                      </select>
                    </label>

                    <label>
                      Traceability
                      <select
                        value={
                          labels[
                            `traceability:${id}`
                          ] ?? ''
                        }
                        onChange={event =>
                          updateLabel(
                            `traceability:${id}`,
                            event.target.value,
                          )
                        }
                      >
                        <option value="">
                          Not reviewed
                        </option>

                        <option value="supports">
                          Supports claim
                        </option>

                        <option value="does_not_support">
                          Does not support
                        </option>

                        <option value="cannot_determine">
                          Cannot determine
                        </option>
                      </select>
                    </label>
                  </div>
                )
              },
            )}

            {selectedRun.claims.length ===
              0 && (
              <p>
                No extracted claims were
                returned for this method.
              </p>
            )}
          </fieldset>

          <fieldset className="evaluation__annotation-block">
            <legend>
              Expected facts
            </legend>

            {workspace.evaluation_reference
              .expected_facts
              .map(fact => (
                <div
                  className="evaluation__review-item"
                  key={fact.fact_id}
                >
                  <h3>{fact.fact_id}</h3>

                  <p>{fact.statement}</p>

                  <label>
                    Coverage
                    <select
                      value={
                        labels[
                          `expected_fact:${fact.fact_id}`
                        ] ?? ''
                      }
                      onChange={event =>
                        updateLabel(
                          `expected_fact:${fact.fact_id}`,
                          event.target.value,
                        )
                      }
                    >
                      <option value="">
                        Not reviewed
                      </option>

                      <option value="present_correct">
                        Present and correct
                      </option>

                      <option value="missing">
                        Missing
                      </option>

                      <option value="incorrect">
                        Incorrect
                      </option>
                    </select>
                  </label>
                </div>
              ))}
          </fieldset>

          <fieldset className="evaluation__annotation-block">
            <legend>
              Required qualifications
            </legend>

            {workspace.evaluation_reference
              .required_qualifications
              .map(item => (
                <div
                  className="evaluation__review-item"
                  key={
                    item.qualification_id
                  }
                >
                  <h3>
                    {item.qualification_id}
                  </h3>

                  <p>
                    {item.requirement}
                  </p>

                  <p className="evaluation__note">
                    Expected interpretation:{' '}
                    {
                      item.expected_interpretation
                    }
                  </p>

                  <label>
                    Qualification coverage
                    <select
                      value={
                        labels[
                          `required_qualification:${item.qualification_id}`
                        ] ?? ''
                      }
                      onChange={event =>
                        updateLabel(
                          `required_qualification:${item.qualification_id}`,
                          event.target.value,
                        )
                      }
                    >
                      <option value="">
                        Not reviewed
                      </option>

                      <option value="present_correct">
                        Present and correct
                      </option>

                      <option value="missing">
                        Missing
                      </option>

                      <option value="incorrect_misleading">
                        Incorrect / misleading
                      </option>
                    </select>
                  </label>
                </div>
              ))}

            {workspace.evaluation_reference
              .required_qualifications
              .length === 0 && (
              <p>
                No required qualifications
                for this snapshot.
              </p>
            )}
          </fieldset>

          <button
            className="evaluation__primary"
            type="button"
            disabled={saving}
            onClick={() => {
              if (!saving) {
                void handleSaveAnnotations()
              }
            }}
          >
            {saving
              ? 'Saving...'
              : 'Save Annotation'}
          </button>
        </section>
      )}

      {workspace && (
        <section className="evaluation__card">
          <h2>
            Evaluation Workspace
          </h2>

          <dl className="evaluation__details">
            <div>
              <dt>Saved annotations</dt>
              <dd>
                {workspace.annotations.length}
              </dd>
            </div>

            <div>
              <dt>Metrics status</dt>
              <dd>
                {workspace.metrics.status}
              </dd>
            </div>
          </dl>

          <p className="evaluation__note">
            Current backend intentionally
            reports metrics as pending until
            the scoring formula is frozen.
          </p>
        </section>
      )}
    </section>
  )
}

export default EvaluationPage
