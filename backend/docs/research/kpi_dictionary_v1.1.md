# KPI Dictionary v1.1

## 1. Purpose

This file freezes the six core retail KPIs used by the prototype and the reliability experiment.

The set is **not claimed to be a universal six-KPI retail standard**. It is an operational set chosen for the UCI Online Retail II transaction schema and for evaluating whether an LLM can summarize value, volume, transaction, customer, and cancellation-sensitive results correctly.

## 2. Why a fixed KPI dictionary is required before generation

A reliability study needs a stable analytical ground truth. If KPI names, formulas, cancellation rules, or customer-identity rules change while prompts and outputs are being evaluated, the experiment no longer compares the same analytical task.

The KPI dictionary is therefore a shared analytical contract for backend calculations, Page 2 dashboard results, Page 3 generation/evidence, Page 4 benchmark inputs, human annotation, and metric calculation.

## 3. Canonical source fields

The backend should normalize uploaded data into canonical fields equivalent to:
- `invoice_no`
- `stock_code`
- `description`
- `quantity`
- `invoice_date`
- `unit_price`
- `customer_id`
- `country`

Accepted source aliases may include UCI names such as `Invoice`, `InvoiceNo`, `Price`, `UnitPrice`, `Customer ID`, and `CustomerID`.

## 4. KPI definitions

### KPI01 — Gross Positive Sales Value

**Formula:** `SUM(quantity × unit_price)`

Eligible rows:
- invoice identifier does not start with `C`;
- `quantity > 0`;
- `unit_price > 0`;
- row is inside the selected date/filter scope.

**Unit:** GBP (£)

**Wording rule:** call this **Gross Positive Sales Value**, not audited revenue.

### KPI02 — Cancellation Value

**Formula:** `SUM(ABS(quantity × unit_price))`

Eligible rows:
- invoice identifier starts with `C`;
- `quantity < 0`;
- `unit_price > 0`;
- row is inside the selected date/filter scope.

Negative-quantity rows whose invoice identifier does not start with `C` must **not** be silently classified as cancellations.

**Unit:** GBP (£)

**Wording rule:** do not describe cancellation value as realized financial loss unless supported by additional evidence.

### KPI03 — Net Transaction Value

**Formula:** `SUM(quantity × unit_price)`

Eligible rows:
- `unit_price > 0`;
- row is inside the selected date/filter scope.

This includes:
- positive purchase rows;
- `C`-marked cancellation rows;
- other positive-price rows with negative quantity.

This KPI intentionally preserves signed transaction effects instead of assuming that every negative quantity is a confirmed cancellation.

**Unit:** GBP (£)

**Wording rule:** this is a project-defined transaction measure, not audited revenue, profit, margin, or cash collected.

### KPI04 — Units Sold

**Formula:** `SUM(quantity)`

Eligible rows:
- invoice identifier does not start with `C`;
- `quantity > 0`;
- `unit_price > 0`;
- row is inside the selected date/filter scope.

Cancellation and negative-quantity rows are excluded.

**Unit:** units

### KPI05 — Sales Invoice Count

**Formula:** `COUNT(DISTINCT invoice_no)`

Eligible rows use the same rules as KPI01:
- invoice identifier does not start with `C`;
- `quantity > 0`;
- `unit_price > 0`.

**Unit:** invoices

One invoice can contain multiple product rows, so row count must not be used as a substitute for sales invoice count.

### KPI06 — Identifiable Purchasing Customers

**Formula:** `COUNT(DISTINCT customer_id)`

Computed over KPI01-eligible rows where `customer_id IS NOT NULL`.

**Unit:** customers

**Qualification:** this measures identifiable purchasing customers only. It must not be presented as the total number of real-world buyers when CustomerID is missing.

## 5. Why these six?

| Analytical role | KPI |
|---|---|
| Positive monetary activity | Gross Positive Sales Value |
| Confirmed cancellation activity | Cancellation Value |
| Signed transaction effect | Net Transaction Value |
| Physical volume | Units Sold |
| Purchase-event frequency | Sales Invoice Count |
| Identifiable customer breadth | Identifiable Purchasing Customers |

These signals are intentionally non-equivalent. Sales value can rise while units fall; invoice count can rise while identifiable customers fall; and customer-level interpretation can be limited by missing CustomerID values.

## 6. Comparison calculations

When comparison mode is enabled, each KPI can have:
- `comparison_id`
- `kpi_id`
- `current_value`
- `comparison_value`
- `absolute_change`
- `percentage_change`
- `direction`
- `percentage_defined`

### Absolute change
`absolute_change = current_value - comparison_value`

### Percentage change
When `comparison_value != 0`:

`percentage_change = ((current_value - comparison_value) / abs(comparison_value)) × 100`

When `comparison_value = 0`:
- `percentage_change = null`
- `percentage_defined = false`

The backend must not report `0%`, `100%`, or infinity for a zero baseline.

### Direction
- current > comparison → `increase`
- current < comparison → `decrease`
- current = comparison → `unchanged`

Direction is numerical only and does not automatically imply improvement or deterioration.

### Edge cases
- current > 0, comparison = 0 → percentage undefined, direction `increase`
- current = 0, comparison = 0 → percentage undefined, direction `unchanged`
- current = 0, comparison > 0 → percentage = -100%, direction `decrease`
- current = comparison → percentage = 0%, direction `unchanged`

All comparisons must use the same KPI definition and active filters in both periods. When comparison mode is disabled, no comparison objects are generated.

## 7. Filter semantics

All KPIs must be recomputed after applying active filters.

Supported prototype filters:
- Country
- Product

Filter values must come from the uploaded dataset, not from hardcoded lists.

## 8. Related deterministic conditions

The KPI layer must preserve enough information for downstream reporting conditions, including:
- zero comparison baseline;
- missing CustomerID;
- non-C negative-quantity adjustments;
- period coverage;
- sparse scope.

Rows with `quantity < 0` and invoice not starting with `C` must remain distinguishable so the backend can generate `non_c_negative_adjustment` rather than classifying them as cancellations.

## 9. Provenance required for KPI results

Each KPI result or linked evidence record should retain enough information to reconstruct:
- KPI ID;
- display name;
- exact numeric value;
- unit;
- analysis period;
- comparison period if enabled;
- active filters;
- formula/rule version;
- evidence/provenance reference.

The normal Page 3 popover may hide internal IDs from users while preserving them in backend data.

## 10. Versioning rule

If a KPI definition, eligibility rule, cancellation rule, or comparison formula changes after experiment freeze, increment the dictionary version and do not mix prior results with the new version.

## 11. References

Chen, D., Sain, S. L., & Guo, K. (2012). *Data mining for the online retail industry: A case study of RFM model-based customer segmentation using data mining.* Journal of Database Marketing & Customer Strategy Management, 19(3), 197–208. https://doi.org/10.1057/dbm.2012.17

Son, J., Kang, J. H., & Jang, S. (2019). *The effects of out-of-stock, return, and cancellation amounts on the order amounts of an online retailer.* Journal of Retailing and Consumer Services, 51, 421–427. https://doi.org/10.1016/j.jretconser.2019.02.008

Chen, D. (2012). *Online Retail II* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CG6D
