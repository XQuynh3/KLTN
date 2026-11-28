"""Shared P04 graded-v2 scorer used by the API and offline CLI.

The canonical upstream P04 script/template package was not present in this
workspace. This implements the rules in the supplied synchronization contract;
parity with that unavailable script is unverified.
"""
from __future__ import annotations

import math
import re
from calendar import month_name, monthrange
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from numbers import Real
from typing import Any


class GradedEvaluationError(ValueError):
    pass


SCORER_VERSION = "p04-graded-score-core-v6-metric-specific-completeness"

_KPI_UNITS = {"KPI01": "GBP", "KPI02": "GBP", "KPI03": "GBP",
              "KPI04": "units", "KPI05": "invoices", "KPI06": "customers"}
_NUMBER_TOKEN = re.compile(r"(?<![\w.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w.])")


def numerical_reference_conflicts(claims: list[dict], run: dict) -> list[dict]:
    """Find definite incorrect labels when one linked ranking row uniquely proves the value.

    The claim must explicitly link a single saved view and its reviewer reason must
    name the KPI, entity, period, and unit. The table provides the frozen group,
    scope/population, and value; precision is compared at the source claim's scale.
    No classification label is used to infer numerical correctness.
    """
    tables = (run.get("generation_input") or {}).get("tables", [])
    if not isinstance(tables, list):
        return []
    conflicts = []
    for claim in claims:
        if (not isinstance(claim, dict) or claim.get("quantitative") is not True or
                claim.get("numerical_status") != "incorrect"):
            continue
        text, reason = claim.get("text"), str(claim.get("reason") or "")
        refs = claim.get("evidence_refs")
        if not isinstance(text, str) or not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], str):
            continue
        tokens = list(_NUMBER_TOKEN.finditer(text))
        if len(tokens) != 1:
            continue
        token = tokens[0].group(0)
        try:
            claim_value = Decimal(token.replace(",", ""))
        except InvalidOperation:
            continue
        precision = len(token.rsplit(".", 1)[1]) if "." in token else 0
        quantum = Decimal(1).scaleb(-precision)
        matches = []
        for table in tables:
            if not isinstance(table, dict) or table.get("view_ref") != refs[0]:
                continue
            ranking = table.get("ranking") or {}
            kpis = table.get("kpi_ids", [])
            kpi = ranking.get("kpi_id")
            if (table.get("group_by") != "country" or not isinstance(kpis, list) or
                    len(kpis) != 1 or kpis[0] != kpi or kpi not in _KPI_UNITS):
                continue
            provenance = table.get("provenance") or {}
            scope = provenance.get("scope") or {}
            table_period = provenance.get("period")
            if (not isinstance(table_period, dict) or table_period != scope.get("analysis_period") or
                    scope.get("comparison_enabled") is True):
                continue
            try:
                period_start = date.fromisoformat(table_period["start"])
                period_end = date.fromisoformat(table_period["end"])
            except (KeyError, TypeError, ValueError):
                continue
            month_labels = (month_name[period_start.month] + f" {period_start.year}",
                            f"tháng {period_start.month}/{period_start.year}")
            if (period_start.day != 1 or period_end.year != period_start.year or
                    period_end.month != period_start.month or
                    period_end.day != monthrange(period_end.year, period_end.month)[1]):
                continue
            if (not re.search(rf"\b{re.escape(kpi)}\b", reason, re.I) or
                    not re.search(rf"\b{re.escape(_KPI_UNITS[kpi])}\b", reason, re.I) or
                    not any(label.casefold() in reason.casefold() for label in month_labels)):
                continue
            for row in table.get("rows", []):
                if not isinstance(row, dict) or row.get("period") != table_period:
                    continue
                entity = row.get("group")
                if not isinstance(entity, str) or not entity.strip() or type(row.get("row_count")) is not int or row["row_count"] <= 0:
                    continue
                entity_aliases = {entity.casefold()}
                if entity.casefold() == "united kingdom":
                    entity_aliases.update(("uk", "united kingdom"))
                elif entity.casefold() in ("eire", "ireland"):
                    entity_aliases.update(("eire", "ireland"))
                if not any(re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", reason, re.I) for alias in entity_aliases):
                    continue
                try:
                    expected = Decimal(str(row[kpi])).quantize(quantum, rounding=ROUND_HALF_UP)
                    rounded_claim = claim_value.quantize(quantum, rounding=ROUND_HALF_UP)
                except (KeyError, InvalidOperation, TypeError):
                    continue
                if expected == rounded_claim:
                    matches.append({"reference_id": refs[0], "entity": entity, "kpi": kpi,
                                    "period": table_period, "unit": _KPI_UNITS[kpi],
                                    "population": {"group_by": table["group_by"], "row_count": row["row_count"],
                                                   "filters": scope.get("filters")},
                                    "precision": precision, "claim_value": str(rounded_claim),
                                    "reference_value": str(expected)})
        if len(matches) == 1:
            conflicts.append({"claim_id": claim.get("claim_id"), "numerical_status": "incorrect",
                              "reason": "Mapped number matches one linked saved evidence row at the claim precision.",
                              "mapping": matches[0]})
    return conflicts


def _weight(value: Any, fact_id: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise GradedEvaluationError(f"Invalid weight for {fact_id}")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise GradedEvaluationError(f"Invalid weight for {fact_id}")
    return value if isinstance(value, int) else number


def _ratio(numerator, denominator, status="complete", **extra):
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None,
            "status": status if denominator else "not_applicable", **extra}


def _validate_reference(reference):
    if not isinstance(reference, dict) or reference.get("protocol_version") != "P04-graded-v2":
        raise GradedEvaluationError("Expected P04-graded-v2 reference")
    facts = reference.get("expected_facts")
    if not isinstance(facts, list):
        raise GradedEvaluationError("Missing expected_facts reference configuration")
    if reference.get("reference_status") not in ("PENDING", "FROZEN", "NOT_APPLICABLE"):
        raise GradedEvaluationError("Invalid reference_status")
    if not isinstance(reference.get("reference_version"), str) or not reference["reference_version"]:
        raise GradedEvaluationError("Missing reference_version")
    ids = [f.get("fact_id") for f in facts if isinstance(f, dict)]
    if len(ids) != len(facts) or any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise GradedEvaluationError("Invalid EF identities")
    for fact in facts:
        if not isinstance(fact.get("statement"), str) or not fact["statement"].strip():
            raise GradedEvaluationError(f"Missing statement for {fact['fact_id']}")
        if "weight" not in fact or "weight_reason" not in fact or "anchors" not in fact:
            raise GradedEvaluationError(f"Incomplete frozen reference for {fact['fact_id']}")
        _weight(fact["weight"], fact["fact_id"])
        anchors = fact["anchors"]
        if (not isinstance(fact["weight_reason"], str) or not fact["weight_reason"].strip() or
                not isinstance(anchors, dict) or set(anchors) != {"0", "1", "2", "3"} or
                any(not isinstance(v, str) or not v.strip() for v in anchors.values())):
            raise GradedEvaluationError(f"Invalid frozen rationale/anchors for {fact['fact_id']}")
        allowed_grades = fact.get("allowed_grades")
        if allowed_grades is None:
            allowed_grades = [0, 1, 2, 3]
        if (not isinstance(allowed_grades, list) or not allowed_grades or
                any(type(g) is not int or g not in (0, 1, 2, 3) for g in allowed_grades) or
                len(allowed_grades) != len(set(allowed_grades))):
            raise GradedEvaluationError(f"Invalid allowed_grades for {fact['fact_id']}")
        for grade in set((0, 1, 2, 3)) - set(allowed_grades):
            anchor = anchors[str(grade)].casefold()
            if "unused" not in anchor and "not used" not in anchor:
                raise GradedEvaluationError(f"Unused grade {grade} must be explicit for {fact['fact_id']}")
        numeric_policy = fact.get("numeric_policy")
        if numeric_policy is not None:
            required = {"accepted_representations", "precision_rule", "allowed_grades",
                        "numeric_error_partial_credit_enabled", "threshold", "threshold_units",
                        "rationale", "boundary_examples"}
            if (not isinstance(numeric_policy, dict) or not required <= set(numeric_policy) or
                    type(numeric_policy.get("numeric_error_partial_credit_enabled")) is not bool):
                raise GradedEvaluationError(f"Invalid numeric_policy for {fact['fact_id']}")
            if numeric_policy["numeric_error_partial_credit_enabled"]:
                threshold = numeric_policy.get("threshold")
                if (isinstance(threshold, bool) or not isinstance(threshold, Real) or
                        not math.isfinite(float(threshold)) or threshold <= 0 or
                        not isinstance(numeric_policy.get("threshold_units"), str) or
                        not numeric_policy["threshold_units"].strip()):
                    raise GradedEvaluationError(f"Invalid numeric partial-credit threshold for {fact['fact_id']}")
            if sorted(numeric_policy.get("allowed_grades", [])) != sorted(allowed_grades):
                raise GradedEvaluationError(f"Numeric policy grades disagree for {fact['fact_id']}")
    if not facts and reference.get("reference_status") != "NOT_APPLICABLE":
        raise GradedEvaluationError("Empty EF reference is not configured as N/A")
    if reference.get("citation_policy") not in ("none", "all_factual"):
        raise GradedEvaluationError("Invalid citation policy")
    return facts


def _graded_coverage(reference, annotation, *, allowed_grade_sources=("human", "human_verified")):
    facts = _validate_reference(reference)
    assessments = annotation.get("ef_assessments")
    if not isinstance(assessments, dict):
        assessments = {}
    ids = {f["fact_id"] for f in facts}
    extra = set(assessments) - ids
    if extra:
        raise GradedEvaluationError(f"Unknown EF IDs: {sorted(extra)}")
    if not facts:
        return {m: _ratio(0, 0, "not_applicable") for m in ("GC", "IWC")}
    # Coverage is complete per metric once every EF has a complete assessment;
    # unrelated claim, scope, or rating gaps must not block GC/IWC.
    complete = annotation.get("annotation_status") == "complete"
    missing = set()
    if complete and ids - set(assessments):
        raise GradedEvaluationError(f"Complete annotation missing EF IDs: {sorted(ids - set(assessments))}")
    grades, weights = [], []
    for fact in facts:
        fid = fact["fact_id"]
        weights.append(_weight(fact["weight"], fid))
        assessment = assessments.get(fid)
        if assessment is None:
            missing.add(fid)
            continue
        if assessment.get("status") not in ("complete", "incomplete"):
            raise GradedEvaluationError(f"Invalid assessment status for {fid}")
        grade = assessment.get("grade")
        if assessment.get("status") == "incomplete" and grade is not None:
            raise GradedEvaluationError(f"Incomplete assessment cannot carry a grade for {fid}")
        if assessment.get("status") == "incomplete" or grade is None:
            missing.add(fid)
            continue
        if assessment.get("status") != "complete":
            raise GradedEvaluationError(f"Complete annotation contains incomplete EF assessment for {fid}")
        issues = assessment.get("unresolved_issues", [])
        if not isinstance(issues, list) or issues:
            raise GradedEvaluationError(f"Complete EF assessment has unresolved issues for {fid}")
        if isinstance(grade, bool) or not isinstance(grade, int) or grade not in (0, 1, 2, 3):
            raise GradedEvaluationError(f"Grade for {fid} must be an integer from 0 to 3")
        if grade not in (fact.get("allowed_grades") or [0, 1, 2, 3]):
            raise GradedEvaluationError(f"Grade {grade} is not allowed for {fid}")
        if not isinstance(assessment.get("reason"), str) or not assessment["reason"].strip():
            raise GradedEvaluationError(f"Missing reason for {fid}")
        claim_ids = assessment.get("claim_ids")
        if not isinstance(claim_ids, list) or any(not isinstance(c, str) or not c for c in claim_ids):
            raise GradedEvaluationError(f"Invalid claim_ids for {fid}")
        annotation_claim_ids = {c.get("claim_id") for c in annotation.get("claims", []) if isinstance(c, dict)}
        if set(claim_ids) - annotation_claim_ids:
            raise GradedEvaluationError(f"Unknown related claim IDs for {fid}")
        allowed_sources = tuple(allowed_grade_sources)
        if reference.get("reference_status") == "PENDING":
            allowed_sources = (*allowed_sources, "fixture")
        if not isinstance(assessment.get("provenance"), dict) or assessment["provenance"].get("source") not in allowed_sources:
            raise GradedEvaluationError(f"Missing independent human assessment provenance for {fid}")
        claims_by_id = {c.get("claim_id"): c for c in annotation.get("claims", []) if isinstance(c, dict)}
        linked = [claims_by_id[cid] for cid in claim_ids if cid in claims_by_id]
        spans = assessment.get("supporting_spans", [])
        source_summary = annotation.get("source_summary")
        if not isinstance(spans, list):
            raise GradedEvaluationError(f"Invalid supporting spans for {fid}")
        for span in spans:
            if not isinstance(span, dict):
                raise GradedEvaluationError(f"Invalid supporting span for {fid}")
            start, end, text = span.get("start"), span.get("end"), span.get("text")
            if (type(start) is not int or type(end) is not int or not isinstance(source_summary, str) or
                    not isinstance(text, str) or start < 0 or end <= start or end > len(source_summary) or
                    source_summary[start:end] != text):
                raise GradedEvaluationError(f"Supporting span is not validated against source summary for {fid}")
        if grade > 0:
            if not claim_ids and not spans:
                raise GradedEvaluationError(f"Positive EF grade has no supporting trace for {fid}")
            if claim_ids and any(not isinstance(c.get("text"), str) or not c.get("text", "").strip() for c in linked):
                raise GradedEvaluationError(f"Positive EF grade has an invalid linked claim for {fid}")
            if claim_ids and source_summary is not None and any(c["text"] not in source_summary for c in linked):
                raise GradedEvaluationError(f"Linked claim is not an exact source-summary span for {fid}")
        if grade == 0 and (claim_ids or spans) and not any(c.get("classification") == "C" or c.get("conflicts_with_reference") is True for c in linked):
            raise GradedEvaluationError(f"Grade zero with present content requires a confirmed unusable/contradicted answer for {fid}")
        grades.append(grade)
    gc_num, gc_den = sum(grades), 3 * len(facts)
    iwc_num = sum(w * g for w, g in zip(weights, grades))
    iwc_den = 3 * sum(weights)
    if missing or len(grades) != len(facts):
        return {"GC": {"numerator": gc_num, "denominator": gc_den, "value": None,
                       "status": "incomplete", "missing_fact_ids": sorted(missing)},
                "IWC": {"numerator": iwc_num, "denominator": iwc_den, "value": None,
                        "status": "incomplete", "missing_fact_ids": sorted(missing)}}
    return {"GC": _ratio(gc_num, gc_den), "IWC": _ratio(iwc_num, iwc_den)}


def _metric_pending(reason="not_supported"):
    return {"numerator": None, "denominator": None, "value": None, "status": "pending", "reason": reason}


def _metric_incomplete(numerator=None, denominator=None):
    return {"numerator": numerator, "denominator": denominator, "value": None, "status": "incomplete"}


def score_evaluation(reference: dict, annotation: dict, *, hrr: dict | None = None,
                     allowed_grade_sources=("human", "human_verified")) -> dict:
    """One versioned score core; unsupported human metrics stay pending."""
    if annotation.get("protocol_version") != "P04-graded-v2":
        raise GradedEvaluationError("Expected P04-graded-v2 annotation")
    if annotation.get("reference_version") != reference.get("reference_version"):
        raise GradedEvaluationError("Reference/annotation version mismatch")
    if annotation.get("annotation_mode") not in ("strict", "final"):
        raise GradedEvaluationError("Invalid annotation_mode")
    _validate_reference(reference)
    claims = annotation.get("claims")
    if not isinstance(claims, list):
        raise GradedEvaluationError("Missing claims")
    ids = [c.get("claim_id") for c in claims if isinstance(c, dict)]
    if len(ids) != len(claims) or any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise GradedEvaluationError("Invalid claim identities")
    status = annotation.get("annotation_status", "incomplete")
    if status not in ("complete", "incomplete"):
        raise GradedEvaluationError("Invalid annotation_status")
    if status == "complete" and (annotation.get("segmentation_complete") is not True or annotation.get("claim_processing_complete") is not True):
        raise GradedEvaluationError("Complete annotation requires completed segmentation and claim/mode processing")
    unresolved = annotation.get("unresolved_issues", [])
    if not isinstance(unresolved, list):
        raise GradedEvaluationError("unresolved_issues must be an array")
    if status == "complete" and unresolved:
        raise GradedEvaluationError("Complete annotation cannot declare unresolved issues")
    if annotation.get("execution_status") == "failed":
        raise GradedEvaluationError("Failed generation cannot receive P04 quality scores")
    human_scoring = any(source in ("human", "human_verified", "auto", "human_added", "human_corrected") for source in allowed_grade_sources)
    if status == "complete" and human_scoring:
        if annotation.get("question_relevance") is None:
            raise GradedEvaluationError("Complete human annotation requires question_relevance")
        if annotation.get("source_summary") != "" and annotation.get("clarity") is None:
            raise GradedEvaluationError("Complete human annotation requires clarity for a nonempty output")
        for index, claim in enumerate(claims):
            if type(claim.get("quantitative")) is not bool:
                raise GradedEvaluationError(f"Complete human annotation missing claims[{index}].quantitative")
            if claim.get("scope_status") not in ("IN", "OUT", "UNASSESSABLE"):
                raise GradedEvaluationError(f"Complete human annotation missing canonical scope for claims[{index}]")
            if claim.get("quantitative") is True and claim.get("numerical_status") not in ("correct", "incorrect", "unverifiable"):
                raise GradedEvaluationError(f"Complete human annotation missing numerical assessment for claims[{index}]")
    ef_assessments = annotation.get("ef_assessments")
    if not isinstance(ef_assessments, dict) or any(not isinstance(v, dict) for v in ef_assessments.values()):
        raise GradedEvaluationError("Invalid EF assessment map")
    coverage_metrics = _graded_coverage(reference, annotation, allowed_grade_sources=allowed_grade_sources)
    if annotation["annotation_mode"] == "strict":
        conflicted_claims = [c for c in claims if c.get("conflicts_with_reference") is True or c.get("classification") == "C"]
        conflicted_claim_ids = {c.get("claim_id") for c in conflicted_claims}
        source_summary = annotation.get("source_summary")
        for fid, item in ef_assessments.items():
            if item.get("grade") == 3:
                linked_conflict = bool(conflicted_claim_ids.intersection(item.get("claim_ids", [])))
                scoped = item.get("entity_scoped_conflict_resolution")
                scoped_claim_id = scoped.get("claim_id") if isinstance(scoped, dict) else None
                scoped_verification = scoped.get("claim_top_k_verification") if isinstance(scoped, dict) else None
                scoped_claim = next((c for c in conflicted_claims if c.get("claim_id") == scoped_claim_id), None)
                # Allow only the validator's explicit entity-level resolution for a
                # compound top-k contradiction. This never clears the claim-level C.
                scoped_entity = str(scoped.get("ef_entity", "")).casefold() if isinstance(scoped, dict) else ""
                aliases = {"united kingdom": ("united kingdom", "uk"), "netherlands": ("netherlands",),
                           "eire": ("eire", "ireland"), "eire (ireland)": ("eire", "ireland")}
                entity_names = aliases.get(scoped_entity, (scoped_entity,))
                claimed_entities = scoped_verification.get("claimed_entities", []) if isinstance(scoped_verification, dict) else []
                normalized_entities = {str(x).casefold() for x in claimed_entities} if isinstance(claimed_entities, list) else set()
                span_has_entity = False
                if isinstance(source_summary, str) and scoped_claim:
                    for supporting in item.get("supporting_spans", []):
                        start, end = supporting.get("start"), supporting.get("end")
                        if type(start) is int and type(end) is int and 0 <= start < end <= len(source_summary):
                            span_text = source_summary[start:end].casefold()
                            if any(name and name in span_text for name in entity_names):
                                span_has_entity = True
                                break
                scoped_conflict_exception = (
                    isinstance(scoped, dict) and scoped.get("result") == "compound_conflict_does_not_refute_this_membership_ef"
                    and scoped_claim is not None and scoped_verification.get("k") == 3
                    and any(name in normalized_entities for name in entity_names)
                    and span_has_entity and scoped_claim_id in item.get("claim_ids", [])
                )
                if scoped_conflict_exception and scoped_claim_id:
                    linked_conflict = bool((conflicted_claim_ids - {scoped_claim_id}).intersection(item.get("claim_ids", [])))
                span_conflict = False
                if isinstance(source_summary, str):
                    for supporting in item.get("supporting_spans", []):
                        start, end = supporting.get("start"), supporting.get("end")
                        if type(start) is not int or type(end) is not int:
                            continue
                        for claim in conflicted_claims:
                            text = claim.get("text")
                            if not isinstance(text, str) or not text:
                                continue
                            offset = 0
                            while True:
                                offset = source_summary.find(text, offset)
                                if offset < 0:
                                    break
                                if start < offset + len(text) and offset < end:
                                    span_conflict = True
                                    break
                                offset += 1
                            if span_conflict:
                                break
                        if span_conflict:
                            break
                # The broad compound claim may overlap a correctly scoped entity span;
                # suppress that overlap only for the single explicitly resolved claim.
                if scoped_conflict_exception and scoped_claim_id:
                    span_conflict = any(
                        start < offset + len(text) and offset < end
                        for supporting in item.get("supporting_spans", [])
                        for start, end in [(supporting.get("start"), supporting.get("end"))]
                        if type(start) is int and type(end) is int
                        for claim in conflicted_claims if claim.get("claim_id") != scoped_claim_id
                        for text in [claim.get("text")] if isinstance(text, str) and text
                        for offset in [source_summary.find(text)] if isinstance(source_summary, str) and offset >= 0
                    )
                if linked_conflict or span_conflict:
                    raise GradedEvaluationError(f"Strict-mode conflict cannot receive grade 3 for {fid}")
    else:
        provenance = annotation.get("annotation_provenance", {})
        required_text = ("source_strict_annotation_id", "remaining_summary", "reassessment_reason")
        if any(not isinstance(provenance.get(k), str) or not provenance[k].strip() for k in required_text) or not isinstance(provenance.get("retracted_claim_ids"), list):
            raise GradedEvaluationError("Final mode requires retraction provenance and reassessment of remaining text")
        if set(provenance["retracted_claim_ids"]) & set(ids):
            raise GradedEvaluationError("Retracted claims cannot remain in final annotations")

    if reference.get("reference_status") == "PENDING":
        pending = {name: _metric_pending("reference_not_frozen") for name in
                   ("GC", "IWC", "SCP", "UCR", "CR", "NC", "QR", "SF", "ECR", "EPR", "QC", "Clarity", "HRR")}
        return {"protocol_version": "P04-graded-v2", "scorer_version": SCORER_VERSION, "reference_version": reference["reference_version"],
                "annotation_mode": annotation["annotation_mode"], "annotation_status": "pending_reference",
                "metrics": pending, "counts": {"claims": len(claims), "expected_facts": len(reference.get("expected_facts", []))}}

    metrics = {**coverage_metrics}
    # Completeness is metric-specific. Annotation-wide incompleteness (for
    # example, an unassessed number) must not erase completed classification.
    labels = [c.get("classification") for c in claims]
    if status == "complete" and any(label not in ("S", "U", "C") for label in labels):
        raise GradedEvaluationError("Complete annotation has unprocessed claim classifications")
    classified = [label for label in labels if label in ("S", "U", "C")]
    d = len(classified)
    excluded = annotation.get("excluded_claims", [])
    exclusion_review_complete = (isinstance(excluded, list) and all(
        isinstance(c, dict) and c.get("factual_status") in ("nonfactual", "context_only", "duplicate")
        and isinstance(c.get("exclusion_reason"), str) and c["exclusion_reason"].strip() for c in excluded))
    active_inventory_known = all(
        c.get("factual_status") == "factual" or c.get("classification") in ("S", "U", "C") or
        (c.get("factual_status") in ("nonfactual", "context_only", "duplicate") and
         isinstance(c.get("exclusion_reason"), str) and bool(c["exclusion_reason"].strip()))
        for c in claims)
    factual_inventory_complete = (annotation.get("segmentation_complete") is True and
                                  not annotation.get("citation_inventory_unresolved") and
                                  active_inventory_known and exclusion_review_complete)
    classification_inventory_complete = (
        factual_inventory_complete and
        annotation.get("claim_processing_complete") is True and
        all(label in ("S", "U", "C") for label in labels))
    metrics.update({"SCP": _ratio(sum(x == "S" for x in classified), d),
                    "UCR": _ratio(sum(x == "U" for x in classified), d),
                    "CR": _ratio(sum(x == "C" for x in classified), d)})
    if not classification_inventory_complete:
        for key in ("SCP", "UCR", "CR"):
            metrics[key] = _metric_incomplete(None, d)

    quantitative_review_missing = any(type(c.get("quantitative")) is not bool for c in claims)
    numeric_claims = [c for c in claims if c.get("quantitative") is True]
    numeric_status = [c.get("numerical_status") for c in numeric_claims]
    numeric_inventory_complete = factual_inventory_complete and all(
        type(c.get("quantitative")) is bool for c in claims)
    if quantitative_review_missing:
        metrics["NC"] = {**_metric_incomplete(None, None), "reason": "quantitative_claim_review_missing"}
    elif any(s not in ("correct", "incorrect", "unverifiable", "unassessed") for s in numeric_status):
        metrics["NC"] = {**_metric_incomplete(None, len(numeric_status)), "reason": "quantitative_status_missing"}
    elif "unassessed" in numeric_status or not numeric_inventory_complete:
        metrics["NC"] = _metric_incomplete(sum(s == "correct" for s in numeric_status), len(numeric_status))
    else:
        metrics["NC"] = _ratio(sum(s == "correct" for s in numeric_status), len(numeric_status))
    scope = [c.get("scope_status") for c in claims]
    if any(s not in ("IN", "OUT", "UNASSESSABLE") for s in scope):
        assessable = [s for s in scope if s in ("IN", "OUT")]
        metrics["SF"] = {**_metric_incomplete(sum(s == "IN" for s in assessable), len(assessable)),
                          "reason": "scope_status_missing"}
    else:
        denom = sum(s in ("IN", "OUT") for s in scope)
        unassessable = sum(s == "UNASSESSABLE" for s in scope)
        if not denom and unassessable:
            metrics["SF"] = {"numerator": 0, "denominator": 0, "value": None,
                              "status": "unassessable", "unassessable_count": unassessable}
        else:
            metrics["SF"] = _ratio(sum(s == "IN" for s in scope), denom,
                                   "complete", unassessable_count=unassessable)
        if not factual_inventory_complete and metrics["SF"]["status"] == "complete":
            metrics["SF"] = {**_metric_incomplete(metrics["SF"]["numerator"], metrics["SF"]["denominator"]),
                              "unassessable_count": metrics["SF"]["unassessable_count"]}

    policy = reference["citation_policy"]
    if policy == "none":
        metrics["ECR"] = {**_ratio(0, 0, "not_applicable"), "reason": "reference_citation_policy_none"}
        metrics["EPR"] = {**_ratio(0, 0, "not_applicable"), "reason": "reference_citation_policy_none"}
    else:
        factual = [c for c in claims if c.get("factual_status") == "factual" or
                   c.get("classification") in ("S", "U", "C")]
        inventory_complete = factual_inventory_complete
        attached_pairs = []
        claim_rows = []
        citation_adjudication_missing = False
        for claim in factual:
            checks = claim.get("citation_checks", [])
            attached_ids = {item.get("citation_id") for item in checks if isinstance(item, dict)
                            and isinstance(item.get("citation_id"), str)}
            if claim.get("citation_review_status") != "assessed":
                citation_adjudication_missing = True
            for item in checks:
                if (not isinstance(item, dict) or not isinstance(item.get("citation_id"), str) or
                        type(item.get("supports_claim")) is not bool):
                    citation_adjudication_missing = True
                    continue
                attached_pairs.append(item["supports_claim"])
            claim_rows.append(any(item.get("supports_claim") is True for item in checks if isinstance(item, dict)))
        if citation_adjudication_missing:
            metrics["ECR"] = {**_metric_incomplete(sum(claim_rows), len(factual)),
                              "reason": "citation_adjudication_missing",
                              "known_factual_claim_count": len(factual)}
            metrics["EPR"] = {**_metric_incomplete(sum(attached_pairs), len(attached_pairs)),
                              "reason": "citation_adjudication_missing",
                              "known_assessed_pair_count": len(attached_pairs)}
        else:
            ecr = _ratio(sum(claim_rows), len(factual)) if factual else _ratio(0, 0, "not_applicable")
            epr = (_ratio(sum(attached_pairs), len(attached_pairs)) if attached_pairs else
                   {**_ratio(0, 0, "not_applicable"), "reason": "no_assessed_attached_citation_pairs_in_output"})
            rejected_proposals = annotation.get("generation_claim_audit", {}).get("rejected_proposals", [])
            if not attached_pairs and isinstance(rejected_proposals, list):
                epr["excluded_unbound_proposal_count"] = len(rejected_proposals)
            if not inventory_complete:
                metrics["ECR"] = {**_metric_incomplete(ecr.get("numerator"), ecr.get("denominator")),
                                  "reason": "factual_claim_inventory_incomplete",
                                  "known_factual_claim_count": len(factual)}
                if epr.get("status") == "not_applicable":
                    metrics["EPR"] = {**_metric_incomplete(0, 0),
                                      "reason": "citation_binding_review_incomplete",
                                      "excluded_unbound_proposal_count": epr.get("excluded_unbound_proposal_count", 0)}
                else:
                    metrics["EPR"] = {**_metric_incomplete(epr.get("numerator"), epr.get("denominator")),
                                      "reason": "citation_binding_review_incomplete"}
            else:
                metrics["ECR"] = ecr
                metrics["EPR"] = epr

    qls = reference.get("required_qualifications")
    qa = annotation.get("qualification_assessments")
    if not isinstance(qls, list) or not isinstance(qa, dict):
        metrics["QC"] = _metric_pending("qualification_assessment_missing")
    else:
        qids = {q.get("qualification_id") for q in qls if isinstance(q, dict)}
        if set(qa) - qids:
            raise GradedEvaluationError("Unknown qualification IDs")
        applicable = {q["qualification_id"] for q in qls if q.get("applicable") is True}
        missing = applicable - set(qa)
        if missing and status == "complete":
            raise GradedEvaluationError(f"Complete annotation missing qualification IDs: {sorted(missing)}")
        vals = [qa[q].get("correct") for q in applicable if q in qa]
        invalid_values = any(v not in (True, False, None) for v in vals)
        pending_values = any(v is None for v in vals)
        if invalid_values:
            metrics["QC"] = _metric_pending("qualification_assessment_invalid")
        elif missing or pending_values:
            metrics["QC"] = {**_metric_incomplete(sum(v is True for v in vals), len(applicable)),
                              "reason": "qualification_assessment_incomplete"}
        else:
            metrics["QC"] = _ratio(sum(v is True for v in vals), len(applicable))

    qr = annotation.get("question_relevance")
    if qr is None:
        metrics["QR"] = {**_metric_incomplete(None, None), "reason": "human_rating_missing"}
    elif isinstance(qr, bool) or not isinstance(qr, int) or qr not in range(4):
        raise GradedEvaluationError("QR must be an integer from 0 to 3")
    else:
        metrics["QR"] = {"numerator": None, "denominator": None, "value": qr, "scale": "0_to_3", "status": "complete"}

    clarity = annotation.get("clarity")
    if annotation.get("source_summary") == "":
        metrics["Clarity"] = _ratio(0, 0, "not_applicable")
    elif clarity is None:
        metrics["Clarity"] = {**_metric_incomplete(None, None), "reason": "human_rating_missing"}
    elif isinstance(clarity, bool) or not isinstance(clarity, int) or clarity not in range(3):
        raise GradedEvaluationError("Clarity must be an integer from 0 to 2")
    else:
        metrics["Clarity"] = {"numerator": None, "denominator": None, "value": clarity, "scale": "0_to_2", "status": "complete"}

    hrr_rating = hrr.get("rating") if isinstance(hrr, dict) else None
    if hrr is not None:
        if (hrr.get("independent_rating") is not True or isinstance(hrr_rating, bool) or
                not isinstance(hrr_rating, int) or hrr_rating not in range(1, 6) or
                not isinstance(hrr.get("created_at"), str) or not isinstance(annotation.get("created_at"), str) or
                hrr["created_at"] >= annotation["created_at"]):
            raise GradedEvaluationError("HRR must be an independent 1-5 rating recorded before reference annotation")
    if hrr_rating is None:
        metrics["HRR"] = _metric_pending("independent_human_rating_missing")
    else:
        metrics["HRR"] = {"value": hrr_rating, "status": "complete", "source": "independent_human"}
    # Each metric above owns its own completion requirements. A gap in another
    # metric or claim field must not erase a valid, independently complete score.
    # Style preference/concision and repetition are separately retained inputs,
    # never inferred from content or folded into factual metrics.
    return {"protocol_version": "P04-graded-v2", "scorer_version": SCORER_VERSION, "reference_version": reference["reference_version"],
            "annotation_mode": annotation["annotation_mode"], "annotation_status": status,
            "metrics": metrics, "counts": {"claims": len(claims), "quantitative_claims": len(numeric_claims),
                        "expected_facts": len(reference["expected_facts"]),
                        "required_qualifications": len(reference.get("required_qualifications", []))}}
