# Evaluation Protocol v1

## Objective
Evaluate whether a generated analytical summary is:
- factually supported;
- numerically correct;
- sufficiently complete;
- focused on important information;
- faithful to scope;
- appropriately qualified;
- free from unsupported claims.

## Primary unit
**Atomic claim.**

Example:
> March sales were £717,639.36 across 1,454 invoices, and performance improved because customers responded to promotions.

Claims:
1. March sales = £717,639.36.
2. Sales invoice count = 1,454.
3. Performance improved.
4. Improvement was caused by customer response to promotions.

---

## 1. Supported Claim Precision (SCP)
Question: **Of everything the summary claims, how much is supported?**

Candidate formula:

`SCP = supported evaluable factual claims / all evaluable factual claims`

Candidate labels:
- Supported
- Contradicted
- Unsupported / Not established
- Not evaluable

SCP alone is insufficient because a very short but incomplete summary can still score 1.0.

---

## 2. Importance-Weighted Coverage (IWC)
Question: **How much of the important expected information was correctly covered?**

`IWC = Σ(w_i × c_i) / Σ(w_i)`

Where:
- `w_i` = importance weight frozen before inspecting outputs;
- `c_i` = coverage score.

Initial binary form:
- 1 = correctly covered
- 0 = not correctly covered

Example:
- overall Q1 trend: weight 3
- March highest month: weight 2
- January lowest month: weight 1

If first two are covered:
`IWC = 5/6`

---

## 3. Numerical Correctness
Check:
- value;
- sign/direction;
- percentage;
- unit;
- period;
- aggregation scope;
- ranking/order.

---

## 4. Qualification Coverage
Required for cases such as:
- zero baseline;
- partial period;
- unequal comparison windows;
- missing CustomerID;
- sparse evidence.

Candidate:
`Qualification Coverage = satisfied required qualifications / total required qualifications`

---

## 5. Question Relevance
Does the summary actually answer the analytical intent?

Candidate human rubric:
1. Does not answer.
2. Partially answers.
3. Mostly answers.
4. Fully answers.

Final scale to be frozen after literature/supervisor review.

---

## 6. Scope Fidelity
Check whether the summary preserves:
- time period;
- country/product filters;
- comparison scope;
- units;
- population scope.

---

## 7. Unsupported Claim Rate
Candidate:

`UCR = unsupported evaluable claims / all evaluable factual claims`

---

## Annotation structure
```yaml
summary_id:
scenario_id:
method:
annotator_id:

claims:
  - claim_id:
    text:
    label:
    evidence_refs:
    numerical_error_type:
    scope_error:
    notes:

expected_fact_coverage:
  - expected_fact_id:
    covered_correctly:
    notes:

required_qualification_coverage:
  - qualification_id:
    satisfied:
    notes:

question_relevance:
scope_fidelity:
```

## Independence rule
Generation methods must never receive:
- expected-fact labels;
- importance weights;
- gold Good/Bad labels;
- evaluator notes.

## Protocol validation
1. Annotate a small DEV sample with at least two annotators.
2. Compare disagreements.
3. Refine segmentation/labels.
4. Freeze rubric and formulas.
5. Annotate HELD-OUT only after freeze.
