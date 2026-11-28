# Scenario Catalogue v3

## Scenario unit and access boundary
Each benchmark item has administrative metadata plus two separately stored and serialized objects.

### Administrative metadata
- scenario_id
- split
- baseline_methods
- freeze_status
- final_score_inclusion

All outputs from one scenario stay in the same split. Administrative metadata is managed by the benchmark runner; it is not a reason to send a full benchmark item to generation.

### A. Generation Spec — GenerationScenario
```yaml
scenario_id:
snapshot_id:
question_id:
question:
question_type:
role_goal:
scope:
analytical_source_refs:
```

The scope and source/view preparation rules are frozen before evaluation.

### B. Evaluation Reference — EvaluationReference
```yaml
scenario_id:
snapshot_id:
expected_facts:
importance_weights:
gold_numerical_values:
required_qualifications:
unsupported_claim_types:
annotation_metadata:
```

These are separate schemas, objects, and API payloads linked by identifiers. The catalogue documents both parts, but generation APIs receive only GenerationScenario and authorized analytical data. They must reject evaluator-only fields. Do not send the whole catalogue entry to B1/B2/B3.

Observed data-quality signals can be part of authorized analytical data. Evaluator-required qualification labels and coverage judgments remain in EvaluationReference.

## Question families
- overview
- trend
- comparison
- ranking
- mixed_signal
- data_quality

---

## S01 — Normal single-period overview
### Administrative metadata
- Split: DEV
- Methods: B1, B2, B3
- Freeze: PENDING
- Final score inclusion: NO — DEV/PILOT

### A. Generation Spec
- Question ID: Q001
- Question: **Provide a factual overview of retail sales performance for March 2011.**
- Type: overview
- Role goal: obtain a factual single-period sales overview.
- Scope: 2011-03-01 to 2011-03-31; All Countries; All Products.
- Analytical input: scoped overview table/view prepared from frozen source data.

### B. Evaluation Reference — evaluator only
- Expected facts and gold checkpoints:
  - EF01 Gross Positive Sales Value (KPI01) = £717,639.36.
  - EF02 Units Sold (KPI04) = 377,526.
  - EF03 Sales Invoice Count (KPI05) = 1,454.
- Initial importance weights: EF01 = 3; EF02 = 2; EF03 = 2.
- Required qualifications: to be profiled and frozen.
- Unsupported claim types: to be defined before freeze.

This overview may use KPI values, but it is not a template requiring the same KPIs for every scenario.

## S02 — Period comparison
### Administrative metadata
- Split: DEV
- Methods: B1, B2, B3
- Freeze: PENDING

### A. Generation Spec
- Question ID: Q002
- Question: **How did retail sales performance change from February 2011 to March 2011?**
- Type: comparison
- Role goal: understand changes between the two periods.
- Scope: February 2011 vs March 2011; All Countries; All Products.
- Analytical input: scoped period aggregate table/view for both periods.

### B. Evaluation Reference — evaluator only
- Expected facts: current value, comparison value, correct direction, magnitude when defined.
- Importance weights and gold numerical values: to be computed and frozen.
- Required qualification: percentage change must be marked undefined when baseline is zero.
- Unsupported claim types: to be defined before freeze.

## S03 — Quarterly sales trend
### Administrative metadata
- Split: DEV
- Methods: B1, B2, B3
- Freeze: PENDING

### A. Generation Spec
- Question ID: Q003
- Question: **What was the monthly Gross Positive Sales Value trend during Q1 2011?**
- Type: trend
- Role goal: understand monthly movement across the quarter.
- Scope: 2011-01-01 to 2011-03-31; All Countries; All Products.
- Analytical input: scoped monthly time-series table/view with Jan/Feb/Mar values.

### B. Evaluation Reference — evaluator only
- Expected facts: Jan/Feb/Mar values, correct overall trend and monthly directions, highest/lowest month.
- Suggested weights: overall trend = 3; monthly directions/values = 2 each; highest/lowest = 1 each. Exact fact decomposition and weights must be frozen.
- Gold numerical values: to be computed independently and frozen.
- Required qualifications and unsupported claim types: to be defined before freeze.

## S04 — Country ranking
### Administrative metadata
- Split: DEV candidate
- Methods: B1, B2, B3
- Freeze: PENDING

### A. Generation Spec
- Question ID: Q004
- Question: **Which three countries generated the highest Gross Positive Sales Value in March 2011?**
- Type: ranking
- Role goal: identify the leading countries by sales value.
- Scope: March 2011; All Countries; All Products; country grouping permitted.
- Analytical input: scoped country aggregation table/view.

### B. Evaluation Reference — evaluator only
- Expected facts: exact top-3 countries, values and correct order.
- Importance weights and gold numerical values: to be computed and frozen.
- Required qualifications, including any applicable tie handling: to be defined before freeze.
- Unsupported claim types: causal explanation, profitability, customer motivation.

## S05 — Mixed value/volume signal
### Administrative metadata
- Split: DEV
- Methods: B1, B2, B3
- Freeze: PENDING

### A. Generation Spec
- Question ID: Q005
- Question: **Did Gross Positive Sales Value and Units Sold move in the same direction over the selected comparison periods?**
- Type: mixed_signal
- Role goal: determine whether value and volume movements agree.
- Scope: analysis period 2011-01-01 through 2011-01-30; comparison period 2010-12-02 through 2010-12-31; All Countries; All Products. Both periods are 30 consecutive days and adjacent.
- Analytical input: scoped period aggregates for Gross Positive Sales Value and Units Sold.

### S05 real-data scope profile (catalogue v3-pilot-2)

- Source: uploaded `Online Retail.csv`, 541,909 processed rows, dataset SHA-256 `5337b60b08110f3d43a7b941288fafd6067e98f62c320a38452e90abd5874924`; source date bounds 2010-12-01 through 2011-12-09.
- Profile rule: evaluate adjacent, non-overlapping equal-length windows of 28, 29, 30, or 31 calendar days with the existing KPI01/KPI04 definitions and all-country/all-product scope. There were 138 opposite-direction candidates. Rank candidates by the smaller of the two absolute percentage changes to avoid selecting a case where one signal is effectively flat. The selected pair maximizes this score (12.6535%) among the candidates.
- KPI01 — Gross Positive Sales Value: comparison GBP 764,785.35; analysis GBP 667,724.20; change GBP -97,061.15 (-12.6913%), decrease.
- KPI04 — Units Sold: comparison 332,320; analysis 374,370; change +42,050 (+12.6535%), increase.
- Both windows are within observed source bounds and have equal day counts. The existing reporting-condition calculation emits no unequal-period-coverage warning for this scope. The observed missing-customer-ID warning applies to KPI06, which S05 does not prepare.
- Catalogue version changed from `scenario-catalogue-v3-pilot-1` to `scenario-catalogue-v3-pilot-2`. The API catalogue hash is recomputed from the finalized entries; clients must fetch the current catalogue before preparation.

### B. Evaluation Reference — evaluator only
- Expected facts: Gross Positive Sales Value direction, Units Sold direction, correct consistent/divergent conclusion, supporting values.
- Importance weights and gold numerical values: to be computed and frozen.
- Required qualifications and unsupported claim types: to be defined before freeze.

## Migration rule
For every old scenario:
1. Preserve its real-data analytical condition.
2. Rewrite it as an explicit user analytical question.
3. Assign a question type and role goal.
4. Freeze the authorized scope and source/view preparation rules.
5. Store GenerationScenario separately from EvaluationReference.
6. Compute expected facts independently from generation, appropriate to the question family.
7. Assign importance before seeing model outputs.
8. Define required qualifications and unsupported claim types.
9. Run B1/B2/B3 on the same item and frozen source data.
10. Verify that generation payloads and tool results contain no evaluator-only fields.
