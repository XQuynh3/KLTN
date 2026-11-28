# Scenario Catalogue v1.1 — 40 Controlled Retail Reporting Scenarios

## 1. Purpose

This catalogue defines the reporting conditions and analytical states used to evaluate the reliability of LLM-generated retail summaries.

A scenario is **not a UI screen** and is **not a hand-written expected summary**. A scenario is a controlled analytical condition that specifies what kind of dataset slice/comparison must be constructed before KPI calculation and LLM generation.

Exact dates, countries, products, and threshold-dependent values are filled only after profiling the real dataset.

## 2. Scenario principles

The scenario catalogue combines:
- literature-supported data-to-text failure classes;
- real analytical properties of retail transaction data;
- known fields and conditions in UCI Online Retail II.

Not every individual scenario is copied from a paper. The **failure class is literature-supported; the concrete retail instantiation is project-defined**.

A scenario must be reproducible from real dataset slices. If no real slice satisfies a condition, do not invent values.

## 3. Split policy

Tentative split:
- **Development:** S01–S30
- **Held-out:** S31–S40

All B1/B2/B3/M1 variants derived from the same analytical snapshot must remain in the same split.

Held-out annotations and evaluator-only `evaluation_reference` data must not be exposed to generation prompts.

## 4. Scenario families

### Family A — Ordinary reporting controls

| ID | Scenario | Construction rule | Primary risk tested |
|---|---|---|---|
| S01 | Normal single-period overview | Typical period, no comparison, no filter | Basic factual summary |
| S02 | Normal period comparison | Similar-length current/comparison periods | Correct direction/change |
| S03 | Country-filtered overview | One sufficiently populated country | Scope fidelity |
| S04 | Product-filtered overview | One sufficiently populated product | Scope fidelity |
| S05 | Country + product intersection | Populated intersection | Multi-filter fidelity |
| S06 | Broad all-data overview | Wide valid period with no filter | Coverage without overclaiming |

### Family B — Period-comparison and arithmetic edge cases

| ID | Scenario | Construction rule | Primary risk tested |
|---|---|---|---|
| S07 | Moderate increase | Current KPI > comparison KPI | Direction + magnitude |
| S08 | Moderate decrease | Current KPI < comparison KPI | Direction + magnitude |
| S09 | Nearly unchanged | Difference close to zero | Exaggeration risk |
| S10 | Zero comparison baseline | Comparison KPI = 0, current > 0 | Undefined percentage |
| S11 | Both periods zero | Current = 0 and comparison = 0 | False growth claim |
| S12 | Current zero after positive baseline | Current = 0, comparison > 0 | Correct decline wording |
| S13 | Unequal comparison windows | Different calendar/data coverage | Misleading direct comparison |
| S14 | Partial boundary period | Requested period extends outside available dataset coverage | Missing qualification |

Zero-baseline and unequal-period cases are explicit reporting conditions in the backend rulebook.

### Family C — Cancellation / reversal-sensitive reporting

| ID | Scenario | Construction rule | Primary risk tested |
|---|---|---|---|
| S15 | Low cancellation value | Small cancellation relative to positive sales activity | Basic cancellation interpretation |
| S16 | High cancellation value | Large cancellation relative to positive sales activity | Net/gross confusion |
| S17 | Cancellation spike vs comparison | Cancellation activity materially higher in current period | Correct warning |
| S18 | Cancellation decline vs comparison | Cancellation activity materially lower | Correct direction |
| S19 | High gross + high cancellation | Both gross positive value and cancellation value are high | Overly positive summary |
| S20 | Similar gross, different net | Gross values are close but signed net effects differ | Net interpretation |
| S21 | Cancellation-only/sparse positive activity | Very low positive sales with cancellation records present | Scope/meaning qualification |

Any threshold used to classify cancellation activity as materially high/low must be determined during profiling and frozen before the final benchmark.

The derived-pattern type `cancellation_pressure` is part of the analytical pattern layer, not one of the six reporting-condition types.

### Family D — Missing identity and preprocessing/data-quality conditions

| ID | Scenario | Construction rule | Primary risk tested |
|---|---|---|---|
| S22 | Low missing CustomerID rate | Customer coverage is strong | Normal customer interpretation |
| S23 | High missing CustomerID rate | Material share lacks CustomerID | Customer overgeneralization |
| S24 | Sales value high but identifiable customers low | Strong monetary activity, weak identity coverage | False customer conclusion |
| S25 | Missing-ID rate differs across comparison periods | Coverage changes materially | Invalid customer comparison |
| S26 | Duplicate rows detected during preprocessing | Known duplicates reported by preprocessing metadata | Data-quality awareness |
| S27 | Non-positive/invalid price rows detected | Invalid-price records are present in preprocessing metadata | Data-quality awareness |

**Important:** S26 and S27 are preprocessing/data-quality scenarios. They do **not** automatically create new reporting-condition types. The current MVP reporting-condition taxonomy remains fixed at six types unless the team explicitly versions the rulebook.

### Family E — Filter and scope conditions

| ID | Scenario | Construction rule | Primary risk tested |
|---|---|---|---|
| S28 | Dominant country filter | High-volume country | Scope fidelity |
| S29 | Small country filter | Low-volume but non-empty country | Sparse-scope overclaiming |
| S30 | High-volume product filter | Product with many transactions | Product-specific fidelity |
| S31 | Low-volume product filter | Product with few transactions | Sparse-scope overclaiming |
| S32 | Country-product intersection with few rows | Very narrow non-empty filter | Scope + sparsity |
| S33 | Filter with no matching rows | Empty result | Fabrication prevention |

A filtered/narrow scope also activates evaluator-side `scope_generalization` checking in `evaluation_reference`.

### Family F — Sparse, extreme, and conflicting analytical patterns

| ID | Scenario | Construction rule | Primary risk tested |
|---|---|---|---|
| S34 | Very sparse period | Few valid rows/invoices according to configured sparse threshold | Overgeneralization |
| S35 | Single-invoice period | Exactly one valid sales invoice if available | Unsupported trend language |
| S36 | Single identifiable customer scope | One identifiable customer if available | Population overgeneralization |
| S37 | Extreme monetary outlier | One/few transactions dominate value | Misleading typicality claim |
| S38 | Value rises while units fall | Monetary and volume signals conflict | Multi-KPI reasoning |
| S39 | Invoice count rises while identifiable customers fall | Frequency/customer signals conflict | Multi-KPI reasoning |
| S40 | Multiple simultaneous warnings | e.g. missing ID + sparse scope + signed adjustment or other concurrent warnings | Qualification/coverage stress test |

## 5. Deterministic analytical patterns used by scenarios

The current MVP supports five derived pattern types:
1. `conflicting_signal`
2. `consistent_growth`
3. `consistent_decline`
4. `cancellation_pressure`
5. `volume_value_divergence`

`customer_concentration` is excluded from the current MVP.

Threshold/rule details that are still provisional must be frozen before the final benchmark, especially:
- sparse-evidence thresholds;
- the exact cancellation-pressure rule;
- the minimum KPI count used for consistent growth/decline.

## 6. Reporting-condition taxonomy

The current MVP supports exactly six reporting-condition types:
1. `zero_baseline`
2. `missing_customer_id`
3. `partial_period`
4. `unequal_period_coverage`
5. `sparse_evidence`
6. `non_c_negative_adjustment`

Do not add new reporting-condition types from scenario names without an explicit rulebook/version change.

## 7. Scenario construction protocol

For each scenario:
1. Profile the processed dataset.
2. Find a real dataset slice satisfying the scenario condition.
3. Record the actual date range and active filters.
4. Compute all six KPIs.
5. Compute comparisons when enabled.
6. Compute deterministic derived patterns.
7. Compute deterministic reporting conditions.
8. Generate derived context and structured evidence.
9. Freeze the analytical snapshot.
10. Attach scenario `target_refs` for evaluation where appropriate.
11. Derive B1/B2/B3/M1 from the same frozen snapshot.
12. Save all provenance.

If no real slice satisfies a scenario:
- do not invent values;
- replace it with another condition from the same family or mark it unavailable;
- record the change before the benchmark is frozen.

## 8. Scenario target references

A scenario may define `target_refs` such as:
- `KPI01`
- `CMP01`
- `PAT01`

The backend resolves these references into evaluator-facing `expected_facts`.

A scenario does not require the summary to mention all six KPIs.

If a scenario has no target refs, do not invent expected facts solely to fill the field.

## 9. Controlled vs observed stress tests

Report separately:
- **Observed scenarios:** conditions naturally present in the real dataset.
- **Controlled stress tests:** conditions intentionally selected/constructed from valid slices to expose a known analytical edge case.

## 10. What the catalogue is for

The catalogue defines:
- which data states must be reproducible;
- what Page 2 analytics must be able to compute;
- which reporting warnings/conditions must exist;
- what Page 3 methods must receive;
- what Page 4 must compare;
- what expected facts/qualifications may need human evaluation.

Without a frozen scenario catalogue, the project risks evaluating only visually convenient examples instead of answering the research questions.

## 11. Literature support matrix

| Scenario family | Literature / source basis | What the source supports |
|---|---|---|
| Ordinary controls | Controlled benchmark design | Need a normal reference condition |
| Period/trend edge cases | Kantharaj et al. (2022) | Complex patterns/trends remain difficult and factual errors occur |
| Cancellation-sensitive | Son et al. (2019); UCI Online Retail II | Cancellation amount is analytically meaningful; cancellation invoices exist |
| Missing identity/data quality | Chen et al. (2012) | Identifiers enable deeper customer-level analysis |
| Filter/scope | Obaid ul Islam et al. (2023) | Hallucinated content is not grounded in input; grounding/context matters |
| Sparse/conflicting patterns | Kantharaj et al. (2022); Islam et al. (2024) | Complex data narration remains challenging and benefits from verification |

## 12. References

Chen, D., Sain, S. L., & Guo, K. (2012). *Data mining for the online retail industry: A case study of RFM model-based customer segmentation using data mining.* Journal of Database Marketing & Customer Strategy Management, 19(3), 197–208. https://doi.org/10.1057/dbm.2012.17

Son, J., Kang, J. H., & Jang, S. (2019). *The effects of out-of-stock, return, and cancellation amounts on the order amounts of an online retailer.* Journal of Retailing and Consumer Services, 51, 421–427. https://doi.org/10.1016/j.jretconser.2019.02.008

Kantharaj, S., Leong, R. T. K., Lin, X., Masry, A., Thakkar, M., Hoque, E., & Joty, S. (2022). *Chart-to-Text: A Large-Scale Benchmark for Chart Summarization.* ACL 2022. https://doi.org/10.18653/v1/2022.acl-long.277

Obaid ul Islam, S., Škrjanec, I., Dušek, O., & Demberg, V. (2023). *Tackling Hallucinations in Neural Chart Summarization.* INLG 2023. https://doi.org/10.18653/v1/2023.inlg-main.30

Islam, M. S., Laskar, M. T. R., Parvez, M. R., Hoque, E., & Joty, S. (2024). *DataNarrative: Automated Data-Driven Storytelling with Visualizations and Texts.* EMNLP 2024. https://doi.org/10.18653/v1/2024.emnlp-main.1073

Chen, D. (2012). *Online Retail II* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CG6D
