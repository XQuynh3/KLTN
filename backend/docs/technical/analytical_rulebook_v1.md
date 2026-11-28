# Analytical Rulebook v1

## 1. KPI rules
- KPI01: `SUM(quantity × unit_price)` where invoice not C, quantity > 0, unit_price > 0.
- KPI02: `SUM(ABS(quantity × unit_price))` where invoice starts C, quantity < 0, unit_price > 0.
- KPI03: `SUM(quantity × unit_price)` where unit_price > 0. Includes non-C negative adjustments.
- KPI04: `SUM(quantity)` over KPI01-eligible rows.
- KPI05: `COUNT(DISTINCT invoice_no)` over KPI01-eligible rows.
- KPI06: `COUNT(DISTINCT customer_id)` over KPI01-eligible rows with non-null customer ID.

## 2. Comparison rules
`absolute_change = current - comparison`.
If comparison != 0: `percentage_change = ((current-comparison)/abs(comparison))*100`.
If comparison = 0: percentage is null and `percentage_defined=false`.
Direction is numerical: increase/decrease/unchanged. Same KPI definition and filters must be used for both periods.

## 3. Derived patterns
### volume_value_divergence — frozen
KPI01 and KPI04 comparisons move in opposite non-unchanged directions.

### conflicting_signal — frozen concept
Relevant activity/performance comparisons include opposing directions. Rule must be deterministic and retain supporting comparison refs.

### consistent_growth — provisional threshold
At least `consistent_min_kpis` relevant comparisons increase and none decrease. Threshold configurable until profiling/freeze.

### consistent_decline — provisional threshold
At least `consistent_min_kpis` relevant comparisons decrease and none increase. Threshold configurable until profiling/freeze.

### cancellation_pressure — provisional final rule
Preferred candidate: Cancellation Value increases and cancellation share (`Cancellation Value / Gross Positive Sales Value`) also increases. Freeze exact rule before held-out benchmark.

## 4. Reporting conditions
Taxonomy is fixed to six types.

### zero_baseline
Trigger when comparison value = 0. Details include KPI/current/baseline/percentage_defined=false. Must create a required qualification that percentage change is undefined.

### missing_customer_id
Relevant population = KPI01-eligible rows before applying CustomerID non-null. Trigger if missing count > 0.
Details: `eligible_rows`, `missing_customer_rows`, `missing_rate`, `coverage_rate`.

### partial_period
Trigger when the requested period extends outside dataset date coverage. Do not trigger merely because the selected period is short.

### unequal_period_coverage
Compare **effective calendar coverage**, not the count of dates with transactions. Effective coverage = requested period clipped to available dataset coverage. Trigger when effective current days != effective comparison days.

### sparse_evidence
Trigger when row count < configured row threshold OR invoice count < configured invoice threshold. Thresholds stay configurable until profiling/freeze.

### non_c_negative_adjustment
Trigger where quantity < 0, invoice not C, unit_price > 0. Details include `row_count` and `adjustment_value = SUM(ABS(quantity × unit_price))`.

## 5. Derived-context templates
- zero_baseline: `Percentage change for {kpi_name} is undefined because the comparison baseline is zero.`
- missing_customer_id: `Customer-level interpretation is limited because {missing_rate_pct}% of relevant records do not contain CustomerID.`
- partial_period: `The selected reporting period is incomplete because available data only covers {actual_start} to {actual_end}.`
- unequal_period_coverage: `The current and comparison periods have unequal data coverage ({current_days} days versus {comparison_days} days), so direct comparison should be interpreted cautiously.`
- sparse_evidence: `The selected analytical scope contains limited evidence ({row_count} rows and {invoice_count} invoices), so the results should be interpreted cautiously.`
- non_c_negative_adjustment: `{row_count} negative-quantity records are not marked as cancellation invoices and should not be interpreted as confirmed cancellations.`

## 6. Evidence rules
Create evidence for KPI, comparison, and derived pattern.
Relationships: `E -> KPI`, `E -> CMP`, `E -> PAT -> source CMPs`.

## 7. Evaluation reference
Expected facts come only from scenario `target_refs`. If no target refs, prefer an empty list to invented intent.
Required qualifications map deterministically from reporting conditions.
Forbidden claim types always include causal explanation, future prediction, profitability claim, customer motivation; add scope generalization for filtered/narrow scope.

## 8. Preprocessing metadata
Duplicate rows and invalid/non-positive-price rows may be reported by Page 1 metadata. They do not create new reporting-condition types in MVP v1.

## 9. Frozen vs provisional
Frozen: KPI/comparison formulas; zero baseline; missing CustomerID; partial-period concept; unequal-period semantics; non-C adjustment; volume-value divergence; six-condition taxonomy; evidence mechanism; derived-context mechanism; forbidden taxonomy.

Provisional: sparse thresholds; consistent-growth/decline minimum count; exact cancellation-pressure rule; scenario target refs; final Page 4 metric formulas.
