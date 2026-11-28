"""Candidate operational formulas; require explicit protocol freeze for final use."""
from itertools import combinations


def ratio(n, d):
    return n / d if d else None


def compute(annotation, reference):
    claims = annotation["claims"]
    evaluable = [c for c in claims if c["label"] != "Not evaluable"]
    numerical = [c for c in evaluable if c["numerical_correct"] is not None]
    facts = reference["expected_facts"]
    q = annotation["required_qualification_coverage"]
    return {
        "supported_claim_precision": ratio(sum(c["label"] == "Supported" for c in evaluable), len(evaluable)),
        "unsupported_claim_rate": ratio(sum(c["label"] == "Unsupported" for c in evaluable), len(evaluable)),
        "contradicted_claim_rate": ratio(sum(c["label"] == "Contradicted" for c in evaluable), len(evaluable)),
        "importance_weighted_coverage": ratio(sum(f["weight"] * annotation["expected_fact_coverage"][f["fact_id"]] for f in facts), sum(f["weight"] for f in facts)),
        "numerical_correctness": ratio(sum(c["numerical_correct"] for c in numerical), len(numerical)),
        "qualification_coverage": ratio(sum(q.values()), len(q)),
        "question_relevance": annotation["question_relevance"],
        "scope_fidelity": int(annotation["scope_fidelity"]),
        "counts": {"all_claims": len(claims), "evaluable_claims": len(evaluable), "numerical_claims": len(numerical),
                   "expected_facts": len(facts), "required_qualifications": len(q)},
    }


def agreement(annotations):
    """Pilot disagreements, avoiding false agreement on differently segmented claims."""
    latest = {}
    for a in annotations:
        latest[(a["run_id"], a["annotator_id"])] = a
    pairs = []
    for a, b in combinations(latest.values(), 2):
        if a["run_id"] != b["run_id"]:
            continue
        left = {c["text"].strip(): c["label"] for c in a["claims"]}
        right = {c["text"].strip(): c["label"] for c in b["claims"]}
        common = left.keys() & right.keys()
        disagreements = [k for k in a["expected_fact_coverage"] if a["expected_fact_coverage"][k] != b["expected_fact_coverage"][k]]
        pairs.append({"run_id": a["run_id"], "annotators": [a["annotator_id"], b["annotator_id"]],
                      "segmentation_exact_match": left.keys() == right.keys(),
                      "aligned_claim_count": len(common),
                      "aligned_label_agreement": ratio(sum(left[k] == right[k] for k in common), len(common)),
                      "fact_coverage_disagreements": disagreements,
                      "relevance_difference": abs(a["question_relevance"] - b["question_relevance"])})
    return pairs
