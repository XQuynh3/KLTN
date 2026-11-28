# Experiment Plan v1.1 — Reliability of LLM-Generated Retail Summaries

## 1. Purpose

This experiment evaluates when LLM-generated summaries of retail analytics become unreliable and whether structured analytical evidence and explicit reporting context improve reliability.

The experiment is intentionally separated from the UI implementation. The UI is the application shell; the experiment defines the analytical contract, controlled inputs, scenarios, annotations, and metrics that make the thesis testable and reproducible.

## 2. Research questions

**RQ1 — Reporting conditions**  
Under which retail reporting conditions do LLM-generated summaries become less reliable?

**RQ2 — Method comparison**  
How do B1, B2, B3, and M1 compare in the reliability of LLM-generated retail summaries?

**RQ3 — Component contribution**  
How do structured evidence and reporting context affect summary reliability, both separately and when used together?

## 3. Dataset

Primary dataset: **UCI Online Retail II**.

Relevant fields include Invoice/InvoiceNo, StockCode, Description, Quantity, InvoiceDate, UnitPrice/Price, CustomerID, and Country. Cancellation invoices are identified by invoice identifiers beginning with `C`.

The experiment uses one primary dataset first. Additional datasets are optional and should not delay the end-to-end baseline.

## 4. Analytical contract

The LLM must not calculate authoritative KPI values from raw transaction rows.

The backend first computes KPI values, period comparisons, derived analytical patterns, reporting conditions, derived context, and evidence using deterministic Python code. These computed results form one canonical `AnalyticalSnapshot`.

The same frozen snapshot is reused by Page 3 and Page 4 so that B1, B2, B3, and M1 are compared on the same analytical state.

The snapshot contains both:
- generation data used to build B1/B2/B3/M1 inputs; and
- `evaluation_reference`, which is evaluator-only answer-key data and must never be sent to the LLM.

## 5. Core KPI set

The experiment uses six core KPIs:
1. Gross Positive Sales Value
2. Cancellation Value
3. Net Transaction Value
4. Units Sold
5. Sales Invoice Count
6. Identifiable Purchasing Customers

These six are not claimed to be a universal retail KPI standard. They are a deliberately compact operational set for this dataset and research question.

The formulas and eligibility rules are frozen in `kpi_dictionary_v1.1.md`.

## 6. Reporting scope

Each analytical snapshot contains one scope:
- analysis period;
- optional comparison period;
- optional Country filter;
- optional Product filter.

The snapshot also contains:
- all six KPI values;
- comparisons when comparison mode is enabled;
- derived patterns;
- reporting conditions;
- deterministic derived context;
- structured evidence;
- evaluator-only evaluation reference;
- provenance.

When comparison mode is disabled, no comparison objects are generated.

## 7. Controlled generation methods

All LLM methods must use the **same analytical snapshot, model, model version, generation settings, output contract, and prompt-version family**. Only the information treatment supplied to the model changes.

### B1 — Basic KPI Prompting

Input:
- scope;
- KPI values;
- comparisons.

No derived patterns, structured evidence, reporting conditions, or derived context are supplied.

B1 still calls the same LLM as the other methods. It is not a deterministic template output.

### B2 — Structured Evidence

Input:
- all B1 inputs;
- derived patterns;
- structured evidence.

No reporting conditions or derived context are supplied.

### B3 — Explicit Reporting Context

Input:
- all B1 inputs;
- reporting conditions;
- deterministic derived context.

No derived patterns or structured evidence package are supplied.

### M1 — Evidence + Context

Input:
- all B1 inputs;
- derived patterns;
- structured evidence;
- reporting conditions;
- deterministic derived context.

### Primary ablation structure

| | No Structured Evidence | Structured Evidence |
|---|---|---|
| No Reporting Context | B1 | B2 |
| Reporting Context | B3 | M1 |

A deterministic non-LLM template may be retained outside the primary ablation as a development/reference utility, but it is **not part of the B1/B2/B3/M1 primary experiment**.

## 8. Reporting conditions

Reporting conditions are produced by deterministic backend rules, not by another LLM.

The current MVP defines six reporting-condition types:
1. `zero_baseline`
2. `missing_customer_id`
3. `partial_period`
4. `unequal_period_coverage`
5. `sparse_evidence`
6. `non_c_negative_adjustment`

These conditions identify analytical limitations that may require explicit qualification.

### Rules whose exact thresholds are not yet frozen
- `sparse_evidence` thresholds remain configurable until dataset profiling is completed.
- Any threshold-based interpretation used elsewhere must be profiled and frozen before the final benchmark.

## 9. Derived context

`derived_context` is generated deterministically from reporting conditions using predefined templates.

It is:
- backend-generated;
- linked to its source reporting condition;
- marked verified;
- reproducible;
- never generated or rewritten by the LLM.

For the main benchmark, B3 and M1 use only backend-derived verified context.

User-provided business context from Page 3 is stored separately, marked unverified, and excluded from the main B1/B2/B3/M1 benchmark.

## 10. Derived analytical patterns

The current MVP uses five deterministic pattern types:
1. `conflicting_signal`
2. `consistent_growth`
3. `consistent_decline`
4. `cancellation_pressure`
5. `volume_value_divergence`

`customer_concentration` is excluded from the current MVP.

The exact final rule for `cancellation_pressure`, and the minimum KPI count used for `consistent_growth` / `consistent_decline`, must be frozen before the final benchmark.

## 11. Scenario design

The benchmark uses **40 controlled scenario slots** covering both ordinary reporting and stress conditions.

Scenario families:
1. Ordinary reporting controls
2. Period-comparison and arithmetic edge cases
3. Cancellation / reversal-sensitive reporting
4. Missing identity and data-quality conditions
5. Filter and scope conditions
6. Sparse, extreme, and conflicting analytical patterns

Exact dates, products, countries, and numeric thresholds are assigned only after profiling the real dataset.

Detailed definitions are maintained in `scenario_catalogue_v1.1.md`.

### Development / held-out split
- S01–S30: development
- S31–S40: held-out

All B1/B2/B3/M1 variants derived from the same analytical snapshot must remain in the same split.

Held-out human reference annotations and `evaluation_reference` must not be exposed to generation prompts.

## 12. Generation protocol

For every scenario:
1. Freeze the processed dataset slice.
2. Compute the six KPIs using deterministic code.
3. Compute comparisons when enabled.
4. Compute derived patterns.
5. Compute reporting conditions.
6. Generate deterministic derived context.
7. Generate structured evidence.
8. Build one canonical analytical snapshot.
9. Derive B1, B2, B3, and M1 projections from that same snapshot.
10. Use the same LLM model/version/configuration for all four methods.
11. Store prompt version, generation input, raw output, parsed output, model metadata, timestamps, and evidence references.
12. Keep `evaluation_reference` excluded from all generation prompts.

Recommended reproducibility controls:
- fixed temperature;
- same maximum output tokens;
- same response schema;
- same base system instruction except for method-specific information treatment;
- retry policy recorded;
- prompt versions immutable during a frozen experiment run.

## 13. Evaluation reference

Each analytical snapshot contains an evaluator-only `evaluation_reference` with three components.

### 13.1 Expected facts
Generated from scenario `target_refs` by resolving referenced KPI, comparison, or derived-pattern objects.

Expected facts are used to evaluate coverage and omission. A scenario does not require all six KPIs to be mentioned.

### 13.2 Required qualifications
Generated deterministically from reporting conditions.

Example: `zero_baseline` → summary must state that percentage change is undefined.

### 13.3 Forbidden claim types
The main benchmark always checks:
- `causal_explanation`
- `future_prediction`
- `profitability_claim`
- `customer_motivation`

When the scope is filtered or otherwise narrow, also check:
- `scope_generalization`

The evaluation reference is stored with the snapshot for Page 4 but must never be sent to the LLM.

## 14. Human annotation protocol

### Claim labels
- Supported
- Incorrect
- Unsupported
- Not verifiable

### Qualification labels
- Present and correct
- Missing
- Incorrect or misleading

### Expected-fact labels
- Present and correct
- Missing
- Incorrect

### Unsupported-claim categories
- causal explanation
- future prediction
- profitability/cost
- customer motivation
- scope overgeneralization
- other

### Traceability labels
- Supports
- Does not support
- Cannot determine

Human reviewers supply labels. Code later computes metrics from those labels.

## 15. Reliability metrics

Current metric dimensions:
1. Numerical Correctness
2. Claim Correctness
3. Unsupported Claim Rate
4. Information Coverage
5. Qualification Coverage
6. Traceability Accuracy

These dimensions are literature-grounded, but the exact claim-level operational formulas are project-defined and must be frozen only after literature review and supervisor confirmation.

Metric formulas must be frozen before held-out evaluation.

## 16. Comparison protocol

Primary comparisons:
- B1 vs B2
- B1 vs B3
- B1 vs M1
- B2 vs M1
- B3 vs M1

Report both:
- aggregate results across all scenarios;
- results by scenario family.

Do not report only one global average because aggregate scores can hide condition-specific failures.

## 17. Application mapping

### Page 1 — Data preparation
Upload, validation, preprocessing, dataset-ready state.

### Page 2 — Analytics
Select date range, optional comparison period, optional Country/Product filters, compute the six KPIs, comparisons, patterns, reporting conditions, context, evidence, and frozen analytical snapshot.

### Page 3 — AI Summary
Choose summary scope, optional user context, select B1/B2/B3/M1, generate one summary, and inspect evidence.

### Page 4 — Evaluation
Run B1/B2/B3/M1 from the same snapshot, collect outputs, perform human annotation, and compute the reliability comparison matrix once metric formulas are frozen.

Static frontend preview content must never be mixed with experimental results.

## 18. Reproducibility artifacts

For each frozen experiment run retain:
- dataset identifier/hash;
- preprocessing version;
- scenario ID;
- KPI dictionary version;
- snapshot ID;
- analytical snapshot;
- method ID;
- generation input;
- prompt version;
- model/version/config;
- raw model output;
- parsed summary;
- human annotations;
- computed metrics.

## 19. References

Chen, D., Sain, S. L., & Guo, K. (2012). *Data mining for the online retail industry: A case study of RFM model-based customer segmentation using data mining.* Journal of Database Marketing & Customer Strategy Management, 19(3), 197–208. DOI: 10.1057/dbm.2012.17

Son, J., Kang, J. H., & Jang, S. (2019). *The effects of out-of-stock, return, and cancellation amounts on the order amounts of an online retailer.* Journal of Retailing and Consumer Services, 51, 421–427. DOI: 10.1016/j.jretconser.2019.02.008

Kantharaj, S. et al. (2022). *Chart-to-Text: A Large-Scale Benchmark for Chart Summarization.* ACL 2022. DOI: 10.18653/v1/2022.acl-long.277

Obaid ul Islam, S. et al. (2023). *Tackling Hallucinations in Neural Chart Summarization.* INLG 2023. DOI: 10.18653/v1/2023.inlg-main.30

Islam, M. S. et al. (2024). *DataNarrative: Automated Data-Driven Storytelling with Visualizations and Texts.* EMNLP 2024. DOI: 10.18653/v1/2024.emnlp-main.1073

**Capability-Aware Learning Analytics (FDSE 2026 accepted manuscript supplied by the project).** Methodological precedent for deterministic analytical grounding, controlled comparison, retained artifacts, and cautious interpretation of complete-configuration comparisons.
