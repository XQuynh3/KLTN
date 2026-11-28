# Experiment Plan v1 — Reliability of LLM-Generated Retail Summaries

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

Relevant fields include Invoice, StockCode, Description, Quantity, InvoiceDate, UnitPrice/Price, CustomerID, and Country. The source dataset explicitly encodes cancellations through invoice identifiers beginning with `C`.

The experiment uses one primary dataset first. Additional datasets are optional and should not delay the end-to-end baseline.

## 4. Analytical contract

The LLM must not calculate the authoritative KPI values from raw rows.

The backend first computes KPI values and reporting conditions using deterministic code (Python/SQL). Those computed results become the verified analytical evidence used for generation and evaluation.

This design is consistent with prior data-to-text work showing that fluent summaries can still contain factual errors and hallucinations, and with evidence-grounded analytics systems that keep numerical computation outside the language model.

## 5. Core KPI set

The experiment uses six core KPIs:
1. Gross Positive Sales Value
2. Cancellation Value
3. Net Transaction Value
4. Units Sold
5. Sales Invoice Count
6. Identifiable Purchasing Customers

These six are not claimed to be a universal retail KPI standard. They are a deliberately compact operational set for this dataset and research question. Together they cover monetary value, cancellation/reversal effect, net value, physical volume, transaction frequency, and identifiable customer coverage.

The rationale and formulas are frozen in `kpi_dictionary_v1.md`.

## 6. Reporting scope

Each analytical snapshot contains:
- analysis start date,
- analysis end date,
- optional comparison period,
- optional Country filter,
- optional Product filter,
- all six KPI values,
- derived reporting/data-quality conditions,
- evidence items used for traceability.

A comparison period is optional. When comparison is disabled, no percentage-change claim should be generated.

## 7. Controlled generation methods

All LLM methods must use the **same analytical snapshot, model, model version, generation settings, and output contract**. Only the evidence/context representation changes.

### B1 — KPI only
Input:
- KPI values
- basic scope metadata required to interpret those values

No structured evidence package and no explicit reporting context.

### B2 — KPI + structured evidence
Input:
- KPI values
- structured evidence records
- scope and provenance attached to evidence

No explicit reporting-context warnings.

### B3 — KPI + reporting context
Input:
- KPI values
- explicit reporting context / limitations

No structured evidence package.

### M1 — structured evidence + reporting context
Input:
- KPI values
- structured evidence
- explicit reporting context / limitations

### Optional B0 — deterministic template
A non-LLM template can be retained as a reference point for simple numerical reporting. It is not part of the B1/B2/B3/M1 ablation.

## 8. Reporting-context generation

Reporting context is produced by deterministic rules, not by another LLM.

Examples include:
- comparison baseline equals zero,
- comparison window differs in length,
- high cancellation ratio,
- missing CustomerID coverage,
- sparse filtered result,
- partial observation window,
- invalid/non-positive price rows encountered during preprocessing.

User-provided business context, when included in Page 3, is stored separately and marked as unverified text. It must not overwrite deterministic analytical evidence.

## 9. Scenario design

The benchmark uses **40 controlled scenario slots** covering both ordinary reporting and stress conditions.

Scenario families:
1. Ordinary reporting controls
2. Period-comparison and arithmetic edge cases
3. Cancellations / reversal-sensitive reporting
4. Missing identity and data-quality conditions
5. Filter and scope conditions
6. Sparse, extreme, and conflicting analytical patterns

The exact dates, products, countries, and row counts are assigned only after profiling the real dataset. The scenario definitions describe the condition to construct, not invented values.

Detailed definitions are frozen in `scenario_catalogue_v1.md`.

### Development / held-out split
Tentative split:
- S01–S30: development
- S31–S40: held-out

If multiple B1/B2/B3/M1 outputs are generated from the same analytical snapshot, all variants from that snapshot must remain in the same split.

Held-out human reference annotations must not be exposed to generation prompts.

## 10. Why these scenario families are research-relevant

The catalogue is based on two sources of evidence:
1. **Observed properties of the retail transaction domain and dataset**: monetary value, invoice frequency, quantity, customer identity, cancellations, filters, and missing identifiers are meaningful analytical dimensions in retail transaction analysis.
2. **Known failure modes in data-to-text generation**: prior chart/data summarization studies report factual errors, hallucinations, and difficulty with complex patterns and trends; verification and better-structured/contextualized evidence have been proposed to reduce such failures.

Therefore, the experiment does not assume that every scenario is copied from one paper. Instead, literature-supported failure classes are instantiated using real conditions available in the selected retail dataset.

## 11. Generation protocol

For every scenario:
1. Freeze the processed dataset snapshot.
2. Compute the six KPIs using deterministic code.
3. Compute reporting conditions using deterministic rules.
4. Build one canonical analytical-evidence object.
5. Derive B1, B2, B3, and M1 inputs from that same object.
6. Use the same LLM model/version/configuration for all four methods.
7. Store prompt version, input, output, model metadata, timestamps, and evidence references.
8. Do not expose human labels or held-out answers to the model.

Recommended reproducibility controls:
- temperature fixed,
- same maximum output tokens,
- same response schema,
- same system instruction except for method-specific evidence/context representation,
- retry policy recorded,
- prompt versions immutable during a frozen experiment run.

## 12. Human annotation protocol

Human reviewers annotate the generated summary at claim level.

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
- prediction
- profitability/cost
- customer motivation
- scope overgeneralization
- other

### Traceability labels
- Supports
- Does not support
- Cannot determine

The reviewer supplies labels. Code computes the final metrics from those labels.

## 13. Reliability metrics

1. Numerical Correctness
2. Claim Correctness
3. Unsupported Claim Rate
4. Information Coverage
5. Qualification Coverage
6. Traceability Accuracy

The metric formulas must be frozen before the held-out evaluation is run.

## 14. Comparison protocol

Primary comparison:
- B1 vs B2
- B1 vs B3
- B1 vs M1
- B2 vs M1
- B3 vs M1

Report both:
- aggregate results across all scenarios,
- results by scenario family.

Do not report only one global average, because aggregate scores can hide condition-specific failures.

## 15. Application mapping

### Page 1 — Data preparation
Upload, validation, preprocessing, dataset-ready state.

### Page 2 — Analytics
Select date range, optional comparison period, optional Country/Product filters, calculate all six KPIs, and display reporting/data-quality conditions.

### Page 3 — AI Summary
Choose summary scope, optional user context, select B1/B2/B3/M1, generate one summary, and inspect inline evidence.

### Page 4 — Evaluation
Prepare all four methods from the same analytical snapshot, generate four outputs, perform human annotation, and compute the reliability comparison matrix.

The frontend prototype may use static preview content while backend/model integration is unfinished. Static preview output must never be mixed with experimental results.

## 16. Reproducibility artifacts

For each frozen experiment run retain:
- dataset identifier/hash,
- preprocessing version,
- scenario ID,
- KPI dictionary version,
- analytical evidence,
- reporting conditions,
- method ID,
- prompt version,
- model/version/config,
- raw model output,
- human annotations,
- computed metrics.

## 17. Literature basis

### Retail analytical basis

**Chen, D., Sain, S. L., & Guo, K. (2012).** *Data mining for the online retail industry: A case study of RFM model-based customer segmentation using data mining.* Journal of Database Marketing & Customer Strategy Management, 19(3), 197–208. DOI: 10.1057/dbm.2012.17

**Son, J., Kang, J. H., & Jang, S. (2019).** *The effects of out-of-stock, return, and cancellation amounts on the order amounts of an online retailer.* Journal of Retailing and Consumer Services, 51, 421–427. DOI: 10.1016/j.jretconser.2019.02.008

### Data-to-text / reliability basis

**Kantharaj, S. et al. (2022).** *Chart-to-Text: A Large-Scale Benchmark for Chart Summarization.* ACL 2022. DOI: 10.18653/v1/2022.acl-long.277

**Obaid ul Islam, S. et al. (2023).** *Tackling Hallucinations in Neural Chart Summarization.* INLG 2023. DOI: 10.18653/v1/2023.inlg-main.30

**Islam, M. S. et al. (2024).** *DataNarrative: Automated Data-Driven Storytelling with Visualizations and Texts.* EMNLP 2024. DOI: 10.18653/v1/2024.emnlp-main.1073

**Capability-Aware Learning Analytics (FDSE 2026 accepted manuscript supplied by the project).** Relevant methodological precedent: numerical claims remain grounded in predefined analytical results; controlled comparison holds dataset/task/model constant; reproducibility artifacts are retained; complete-configuration comparisons should not be misrepresented as isolated causal effects when multiple components vary together.
