# Canonical Schema v1

## 1. Purpose
This is the field-level source of truth. Canonical Python implementation: `backend/app/models/schemas.py`.

## 2. Conventions
Dates are ISO `YYYY-MM-DD`. Timestamps are timezone-aware ISO 8601 UTC. Monetary values are numeric JSON values. Display formatting belongs in `display_value`.

## 3. Scope
```json
{
  "analysis_period": {"start":"2010-01-01","end":"2010-01-31"},
  "comparison_enabled": true,
  "comparison_period": {"start":"2009-12-01","end":"2009-12-31"},
  "filters": {"country":"United Kingdom","product":null}
}
```
Rules: comparison period is null when disabled and required when enabled. Filters are `string | null`.

## 4. KPI
```json
{"id":"KPI01","name":"Gross Positive Sales Value","value":12500.0,"unit":"GBP","formula_id":"F01"}
```
IDs: KPI01 Gross Positive Sales Value; KPI02 Cancellation Value; KPI03 Net Transaction Value; KPI04 Units Sold; KPI05 Sales Invoice Count; KPI06 Identifiable Purchasing Customers.

## 5. Comparison
```json
{
  "comparison_id":"CMP01","kpi_id":"KPI01",
  "current_value":12500.0,"comparison_value":10000.0,
  "absolute_change":2500.0,"percentage_change":25.0,
  "direction":"increase","percentage_defined":true
}
```
`direction`: `increase | decrease | unchanged`. `percentage_change`: `number | null`.

## 6. DerivedPattern
```json
{"pattern_id":"PAT01","type":"volume_value_divergence","statement":"Gross Positive Sales Value increased while Units Sold decreased.","supporting_refs":["CMP01","CMP04"]}
```
`type`: `conflicting_signal | consistent_growth | consistent_decline | cancellation_pressure | volume_value_divergence`.
`customer_concentration` is not in MVP v1.

## 7. ReportingCondition
```json
{
  "condition_id":"RC01","type":"missing_customer_id","severity":"warning",
  "applies_to":["KPI06"],
  "message":"Customer-level interpretation is limited because some relevant records do not contain CustomerID.",
  "details":{"eligible_rows":5000,"missing_customer_rows":1000,"missing_rate":0.2,"coverage_rate":0.8}
}
```
Canonical field is `applies_to`, not `supporting_refs`.
`type`: `zero_baseline | missing_customer_id | partial_period | unequal_period_coverage | sparse_evidence | non_c_negative_adjustment`.
`severity`: `info | warning`.

## 8. DerivedContext
```json
{"context_id":"CTX01","source_condition_ref":"RC01","type":"data_quality","text":"Customer-level interpretation is limited because 20.0% of relevant records do not contain CustomerID.","verified":true}
```
Backend-derived context always has `verified=true`.

## 9. UserProvidedContext
```json
{"context_id":"UCTX01","text":"Belgium was running a Christmas promotion.","verified":false}
```
Canonical type: `UserProvidedContext | null`. It is not a list.

## 10. ContextBundle
```json
{"derived":[],"user_provided":null}
```

## 11. Evidence
```json
{"evidence_id":"E03","type":"derived_pattern","supports_refs":["PAT01"],"source_refs":["CMP01","CMP04"],"display_value":null,"description":"Sales value increased while units sold decreased."}
```
Canonical field is `type`, not `evidence_type`.
`type`: `kpi | comparison | derived_pattern`.

## 12. ExpectedFact
```json
{"fact_id":"EF01","fact_type":"comparison","statement":"Gross Positive Sales Value increased from 10,000 GBP to 12,500 GBP.","supporting_refs":["CMP01"],"importance":"high"}
```
`fact_type`: `kpi | comparison | derived_pattern`. `importance`: `high | medium | low`.

## 13. RequiredQualification
```json
{"qualification_id":"Q01","trigger_condition_ref":"RC01","requirement_type":"data_quality","requirement":"The summary must qualify customer-level interpretation because some relevant records lack CustomerID.","expected_interpretation":"Customer counts refer only to identifiable purchasing customers and must not be generalized to all customers."}
```

## 14. ForbiddenClaimType
Canonical form is an object, not a bare string.
```json
{"type":"causal_explanation","description":"Do not infer causal relationships from descriptive retail transaction data."}
```
`type`: `causal_explanation | future_prediction | profitability_claim | customer_motivation | scope_generalization`.

## 15. EvaluationReference
```json
{"expected_facts":[],"required_qualifications":[],"forbidden_claim_types":[]}
```
Stored in the snapshot for Page 4; never sent to the LLM.

## 16. Provenance
Minimum structure:
```json
{"dataset_hash":null,"preprocessing_version":"v1","kpi_dictionary_version":"v1.1","rulebook_version":"v1","scenario_id":null,"created_at":"2026-10-22T12:00:00Z","metadata":{}}
```

## 17. AnalyticalSnapshot
```json
{
  "snapshot_id":"snap_001","dataset_id":"dataset_001","schema_version":"1.0",
  "scope":{},
  "analytical_results":{"kpis":[],"comparisons":[],"derived_patterns":[]},
  "interpretation":{"reporting_conditions":[],"context":{"derived":[],"user_provided":null}},
  "grounding":{"evidence":[]},
  "evaluation_reference":{"expected_facts":[],"required_qualifications":[],"forbidden_claim_types":[]},
  "provenance":{}
}
```
One snapshot = one dataset + one selected scope.

## 18. ScenarioDefinition
```json
{"scenario_id":"S38","target_refs":["CMP01","PAT01"]}
```
Scenario may be null for interactive Page 2 use.

## 19. SummaryScope
```json
{"type":"entire_analysis","kpi_id":null}
```
or
```json
{"type":"single_kpi","kpi_id":"KPI01"}
```
`type`: `entire_analysis | single_kpi`. `kpi_id` is required for `single_kpi`.

## 20. GenerationClaim
```json
{"text":"Gross Positive Sales Value increased by 25.0%.","supporting_refs":["CMP01"]}
```
Every supporting ref must be visible in the method's generation input.

## 21. SummaryRun
```json
{
  "run_id":"run_001","snapshot_id":"snap_001","method":"B1",
  "summary_scope":{"type":"entire_analysis","kpi_id":null},
  "provider":"google","model":"example-model",
  "generation_config":{"temperature":0,"max_output_tokens":700},
  "prompt_version":"v1","prompt":"...","generation_input":{},
  "raw_output":"...","summary":"...","claims":[],"created_at":"2026-10-22T12:00:00Z"
}
```
`method`: `B1 | B2 | B3 | M1`.
