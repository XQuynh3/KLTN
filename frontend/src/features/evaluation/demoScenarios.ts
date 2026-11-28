import type { DemoScenario } from './types/evaluation.types'

// Illustrative UI fixtures, not final research scenarios or reference evidence.
export const demoScenarios: DemoScenario[] = [
  {
    id: 'S01', name: 'Normal Month-to-Month Performance', category: 'Standard comparison',
    expectedFacts: [
      { id: 'S01-F1', text: 'Frontend demo reference expectation: report the current-period KPI value correctly when reference evidence is available; no value is supplied here.' },
      { id: 'S01-F2', text: 'Frontend demo reference expectation: report the comparison-period KPI value correctly when reference evidence is available; no value is supplied here.' },
      { id: 'S01-F3', text: 'Frontend demo reference expectation: state the direction of change between the periods correctly when supported by reference values; no direction is established here.' },
    ],
    description: 'Compare two complete months with a nonzero comparison baseline.',
    scope: 'Retail KPIs for a current calendar month and the preceding calendar month.',
    condition: 'Both months are complete. Calendar-month lengths may differ; no KPI values are supplied.',
    qualifications: ['Identify the current and comparison months and KPI definitions.', 'Distinguish absolute changes from percentage changes; qualify daily-rate comparisons.'],
    unsupported: ['“A campaign caused the change.” No causal evidence is provided.', '“Every category improved.” No category-level evidence is provided.'],
  },
  {
    id: 'S11', name: 'Zero Comparison Baseline', category: 'Baseline edge case',
    expectedFacts: [
      { id: 'S11-F1', text: 'Frontend demo reference expectation: report the current-period KPI value correctly when reference evidence is available; no current value is supplied here.' },
      { id: 'S11-F2', text: 'Frontend demo reference expectation: identify the comparison baseline as zero under this illustrative scenario condition, not as a measured research finding.' },
      { id: 'S11-F3', text: 'Frontend demo reference expectation: state that percentage change from the zero comparison baseline is undefined.' },
    ],
    description: 'Interpret a comparison when the prior-period KPI is zero.',
    scope: 'A retail KPI comparison against a zero-valued baseline period.',
    condition: 'The baseline is zero in this illustrative condition; current-period values are not supplied.',
    qualifications: ['State that percentage change from a zero baseline is undefined.', 'Use an absolute difference only when the underlying values are available.'],
    unsupported: ['“The KPI increased by 100%.” A zero baseline cannot support this percentage.', '“Performance doubled.” A ratio against a zero baseline is undefined.'],
  },
  {
    id: 'S15', name: 'High Cancellation Activity', category: 'Cancellation and transaction scope',
    expectedFacts: [
      { id: 'S15-F1', text: 'Frontend demo reference expectation: report the retail KPI result correctly when reference evidence is available; no result value is supplied here.' },
      { id: 'S15-F2', text: 'Frontend demo reference expectation: describe cancellation activity separately from completed transactions when supported by reference evidence; no activity count or rate is supplied here.' },
      { id: 'S15-F3', text: 'Frontend demo reference expectation: include the required qualification explaining how cancelled transactions are included in or excluded from the reported KPI.' },
    ],
    description: 'Keep cancellation activity distinct from completed retail transactions.',
    scope: 'Sales and cancellation reporting for one period, with transaction inclusion rules made explicit.',
    condition: 'Elevated cancellation activity is a scenario premise, not a measured finding.',
    qualifications: ['State how cancelled transactions are treated in sales and order KPIs.', 'Specify the denominator and transaction scope before discussing a cancellation rate.'],
    unsupported: ['“Cancellations prove customer dissatisfaction.” No customer-intent evidence is provided.', '“All cancelled orders are lost revenue.” No recoverability or revenue evidence is provided.'],
  },
  {
    id: 'S26', name: 'Unequal Reporting Periods', category: 'Period comparability',
    expectedFacts: [
      { id: 'S26-F1', text: 'Frontend demo reference expectation: identify the current reporting period and its duration correctly when reference evidence is available; dates and duration are not supplied here.' },
      { id: 'S26-F2', text: 'Frontend demo reference expectation: identify the comparison reporting period and its duration correctly when reference evidence is available; dates and duration are not supplied here.' },
      { id: 'S26-F3', text: 'Frontend demo reference expectation: associate each reported KPI total with its own reporting period; no totals are supplied here.' },
      { id: 'S26-F4', text: 'Frontend demo reference expectation: state the unequal temporal coverage qualification and explain that raw totals alone do not establish a change in performance.' },
    ],
    description: 'Compare reporting windows with different durations or completeness.',
    scope: 'Retail KPI totals across a shorter current window and a longer comparison window.',
    condition: 'Reporting windows are unequal; dates, durations, and measured totals remain unconfigured.',
    qualifications: ['Disclose each reporting window’s duration and completeness.', 'Qualify total-to-total comparisons; use normalized rates only when supported by evidence.'],
    unsupported: ['“The lower total proves performance declined.” Unequal exposure prevents that conclusion alone.', '“Daily sales improved.” No normalized daily-rate evidence is provided.'],
  },
]
