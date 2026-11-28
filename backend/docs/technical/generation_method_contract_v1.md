# Generation Method Contract v1

## 1. Common controls
All methods use the same snapshot, provider, model/version, generation configuration, response schema, summary scope, and frozen prompt-version family.
Current prototype recommendation: temperature 0, max_output_tokens 700.

## 2. B1
Input only: `scope`, `kpis`, `comparisons`.
Exclude: derived patterns, evidence, reporting conditions, derived context, evaluation reference.

## 3. B2
Input: B1 + `derived_patterns` + `evidence`.
Exclude: reporting conditions, derived context, evaluation reference.

## 4. B3
Input: B1 + `reporting_conditions` + `derived_context`.
Exclude: derived patterns, evidence, evaluation reference.

## 5. M1
Input: B1 + derived patterns + evidence + reporting conditions + derived context.
Exclude: evaluation reference.

## 6. Ablation matrix
| | No Structured Evidence | Structured Evidence |
|---|---|---|
| No Reporting Context | B1 | B2 |
| Reporting Context | B3 | M1 |

## 7. Summary scope
`entire_analysis | single_kpi`.
For single KPI, deterministically retain only the selected KPI and directly relevant comparison/pattern/evidence/context items.

## 8. User context
Interactive Page 3 may accept optional user text. Store separately, mark unverified, do not treat as analytical truth or causal evidence, and exclude from the main benchmark.

## 9. LLM output contract
```json
{"summary":"...","claims":[{"text":"...","supporting_refs":["CMP01"]}]}
```
Supporting refs must be visible in the method generation input. Retain raw output before parsing.

## 10. Leakage prohibition
Never send evaluation_reference, human annotations, held-out labels, or metric results to the model.

## 11. Run persistence
Store run ID, snapshot ID, method, summary scope, provider/model, config, prompt version, exact prompt, exact generation input, raw output, parsed summary/claims, timestamp.
