# KPI Dictionary v1

## 1. Purpose

This file freezes the six core retail KPIs used by the prototype and the reliability experiment.

The set is **not claimed to be a universal six-KPI retail standard**. It is an operational set chosen for the UCI Online Retail II transaction schema and for evaluating whether an LLM can summarize value, volume, transaction, customer, and cancellation-sensitive results correctly.

## 2. Why a fixed KPI dictionary is required before generation

A reliability study needs a stable ground truth. If KPI names, formulas, cancellation rules, or customer-identity rules change while prompts and outputs are being evaluated, the experiment no longer compares the same analytical task.

The KPI dictionary therefore acts as an analytical contract shared by:
- backend calculations,
- Page 2 dashboard,
- Page 3 summary evidence,
- Page 4 benchmark inputs,
- human annotation,
- metric calculation.

## 3. Literature-supported rationale

Chen et al. (2012), using online-retail transaction data, explicitly:
- selects Invoice, Quantity, Price, date, and customer/location identifiers for analysis,
- creates an `Amount` variable as `Quantity × Price`,
- uses transaction **Frequency** and **Monetary** value as core customer-analysis dimensions.

This directly supports transaction count and monetary-value measures in our analytical core.

Son et al. (2019) studies return and cancellation amounts as meaningful retail-performance variables, supporting a separate cancellation-sensitive measure rather than silently mixing all reversed transactions into sales.

The UCI Online Retail II schema explicitly identifies invoice, quantity, unit price, customer identifier, country, and cancellation invoices.

## 4. KPI definitions

### KPI01 — Gross Positive Sales Value

**Question answered:** How much positive transaction value was recorded for valid non-cancelled sales in the selected scope?

**Formula:** `SUM(Quantity × UnitPrice)` over valid positive sales rows.

Recommended eligibility:
- invoice is not a cancellation,
- Quantity > 0,
- UnitPrice > 0,
- row is inside the selected date/filter scope.

**Unit:** GBP (£)

**Important wording rule:** call this **Gross Positive Sales Value**, not audited revenue.

**Literature basis:** Chen et al. (2012) derives transaction Amount as Quantity × Price and uses monetary value as a core retail analytical variable.

### KPI02 — Cancellation Value

**Question answered:** How much transaction value is associated with cancellation records in the selected scope?

**Formula:** `ABS(SUM(Quantity × UnitPrice))` over cancellation rows, using the project’s frozen cancellation rule.

Primary dataset rule:
- invoice identifier begins with `C`.

**Unit:** GBP (£)

**Important wording rule:** do not describe all cancellation value as realized financial loss unless the data supports that interpretation.

**Literature basis:** Son et al. (2019) treats cancellation amounts as a meaningful online-retail performance variable. UCI Online Retail II explicitly marks cancellation invoices.

### KPI03 — Net Transaction Value

**Question answered:** What is the transaction value after subtracting measured cancellation value from gross positive sales value?

**Formula:** `Gross Positive Sales Value - Cancellation Value`

**Unit:** GBP (£)

**Important wording rule:** this is a project-defined transaction measure, not audited accounting revenue, profit, or cash collected.

**Rationale:** keeping gross, cancellation, and net values separate allows the LLM to be tested on cancellation-sensitive interpretation instead of receiving only one blended number.

### KPI04 — Units Sold

**Question answered:** How many positive product units were recorded as sold in the selected scope?

**Formula:** `SUM(Quantity)` over valid positive, non-cancelled sales rows.

**Unit:** units

**Literature basis:** Quantity is a primary transaction variable in Chen et al. (2012) and in the UCI Online Retail II schema. It captures sales volume independently from monetary value.

### KPI05 — Sales Invoice Count

**Question answered:** How many distinct non-cancelled sales invoices occurred in the selected scope?

**Formula:** `COUNT(DISTINCT Invoice)` over valid positive sales rows.

**Unit:** invoices

**Literature basis:** Chen et al. (2012) uses transaction frequency as a core RFM dimension and treats invoice/transaction records as the basis of purchase-frequency analysis.

**Why invoice count instead of row count:** one invoice can contain multiple product lines. Counting rows would measure line items, not purchase transactions.

### KPI06 — Identifiable Purchasing Customers

**Question answered:** How many distinct purchasing customers can be identified in the selected scope?

**Formula:** `COUNT(DISTINCT CustomerID)` over valid positive sales rows where CustomerID is not missing.

**Unit:** customers

**Literature basis:** customer-centric retail analysis depends on trackable customer identifiers. Chen et al. (2012) explicitly discusses identification as enabling deeper customer analysis, and RFM is calculated at customer/entity level.

**Important qualification:** this KPI measures only customers with a usable CustomerID. It is not the same as the total number of real-world buyers when CustomerID is missing.

## 5. Why exactly these six?

The six KPIs cover six distinct analytical roles:

| Role | KPI |
|---|---|
| Positive monetary activity | Gross Positive Sales Value |
| Reversal/cancellation pressure | Cancellation Value |
| Combined monetary result | Net Transaction Value |
| Physical volume | Units Sold |
| Purchase-event frequency | Sales Invoice Count |
| Identifiable customer breadth | Identifiable Purchasing Customers |

This combination is useful for the thesis because the LLM must reconcile related but non-identical signals. For example:
- sales value can rise while units fall,
- invoice count can rise while customer count falls,
- gross sales can be high while cancellation value is also high,
- customer-level interpretation may be weak when CustomerID coverage is poor.

## 6. Why not add more KPIs yet?

Measures such as average order value, units per invoice, cancellation rate, value per customer, or growth percentage can be **derived** from the six core measures plus scope metadata.

For the baseline experiment, keeping the core set compact:
1. reduces prompt/evidence complexity,
2. makes human annotation easier and more reproducible,
3. isolates reliability problems before expanding the analytical surface.

Additional KPIs can be added later only by versioning this dictionary.

## 7. Comparison calculations

When a comparison period is enabled, each KPI can have:
- current value,
- comparison value,
- absolute change,
- percentage change when mathematically defined.

**Percentage change:** `((current - comparison) / comparison) × 100`

If comparison value = 0:
- percentage change is undefined,
- do not generate a numeric percentage,
- emit an explicit reporting condition.

## 8. Filter semantics

All KPIs must be recomputed after applying active filters.

Supported prototype filters:
- Country
- Product

Filter values must come from the uploaded dataset, not from hardcoded lists.

## 9. Provenance required for each KPI result

Each KPI evidence item should retain internally:
- KPI ID,
- display name,
- exact numeric value,
- unit,
- analysis period,
- comparison period if enabled,
- active filters,
- formula/rule version,
- evidence/provenance ID.

The normal Page 3 popover should show user-friendly provenance but does not need to expose internal evidence IDs.

## 10. References

Chen, D., Sain, S. L., & Guo, K. (2012). *Data mining for the online retail industry: A case study of RFM model-based customer segmentation using data mining.* Journal of Database Marketing & Customer Strategy Management, 19(3), 197–208. https://doi.org/10.1057/dbm.2012.17

Son, J., Kang, J. H., & Jang, S. (2019). *The effects of out-of-stock, return, and cancellation amounts on the order amounts of an online retailer.* Journal of Retailing and Consumer Services, 51, 421–427. https://doi.org/10.1016/j.jretconser.2019.02.008

Chen, D. (2012). *Online Retail II* [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CG6D
