"""Deterministic Page 1–2 analytical engine.

Rules conform to canonical_schema_v1 + analytical_rulebook_v1.
Threshold-based rules marked provisional remain configurable until profiling/freeze.
"""
from __future__ import annotations

import os
from datetime import date
from typing import Any

import pandas as pd
from fastapi import HTTPException

from .schemas import (
    AnalyticsRequest,
    AnalyticalSnapshot,
    Period,
)

KPI_NAMES = (
    "Gross Positive Sales Value",
    "Cancellation Value",
    "Signed Transaction Value",
    "Units Sold",
    "Sales Invoice Count",
    "Identifiable Purchasing Customers",
)
UNITS = ("GBP", "GBP", "GBP", "units", "invoices", "customers")

FORBIDDEN_DESCRIPTIONS = {
    "causal_explanation": "Do not infer causal relationships from descriptive retail transaction data.",
    "future_prediction": "Do not make future forecasts or predictions from historical descriptive data.",
    "profitability_claim": "Do not make profitability, profit, or margin claims because cost information is unavailable.",
    "customer_motivation": "Do not infer customer intent, preference, or motivation from transaction records.",
    "scope_generalization": "Do not generalize findings from a filtered or narrow analytical scope to the overall business.",
}

CONTEXT_TYPE = {
    "zero_baseline": "comparison_limitation",
    "missing_customer_id": "data_quality",
    "partial_period": "period_coverage",
    "unequal_period_coverage": "comparison_limitation",
    "sparse_evidence": "evidence_limitation",
    "non_c_negative_adjustment": "transaction_interpretation",
}


def limit_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


def filter_scope(df: pd.DataFrame, period: Period, country: str | None, product: str | None) -> pd.DataFrame:
    mask = df.invoice_date.dt.date.between(period.start, period.end)
    if country:
        mask &= df.country.eq(country).fillna(False)
    if product:
        mask &= (df.stock_code.eq(product) | df.description.eq(product)).fillna(False)
    return df[mask].copy()


def classify(df: pd.DataFrame):
    invoices = df.invoice_no.fillna("").str.strip().str.upper()
    canc = invoices.str.startswith("C")
    posprice = df.unit_price.gt(0).fillna(False)
    sale = (~canc) & df.quantity.gt(0).fillna(False) & posprice
    cancellation = canc & df.quantity.lt(0).fillna(False) & posprice
    non_c_negative = (~canc) & df.quantity.lt(0).fillna(False) & posprice
    return sale, cancellation, posprice, non_c_negative


def compute_kpis(df: pd.DataFrame) -> list[dict[str, Any]]:
    sale, cancellation, posprice, _ = classify(df)
    values: list[float | int] = [
        float((df.loc[sale, "quantity"] * df.loc[sale, "unit_price"]).sum()),
        float((df.loc[cancellation, "quantity"] * df.loc[cancellation, "unit_price"]).abs().sum()),
        float((df.loc[posprice, "quantity"] * df.loc[posprice, "unit_price"]).sum()),
        int(df.loc[sale, "quantity"].sum()),
        int(df.loc[sale, "invoice_no"].nunique()),
        int(df.loc[sale & df.customer_id.notna(), "customer_id"].nunique()),
    ]
    return [
        {
            "id": f"KPI{i:02d}",
            "name": name,
            "value": value,
            "unit": UNITS[i - 1],
            "formula_id": f"F{i:02d}",
        }
        for i, (name, value) in enumerate(zip(KPI_NAMES, values), 1)
    ]


def compare(current: list[dict], previous: list[dict]) -> list[dict]:
    output = []
    for i, (cur, prev) in enumerate(zip(current, previous), 1):
        a, b = cur["value"], prev["value"]
        direction = "increase" if a > b else "decrease" if a < b else "unchanged"
        output.append(
            {
                "comparison_id": f"CMP{i:02d}",
                "kpi_id": cur["id"],
                "current_value": a,
                "comparison_value": b,
                "absolute_change": a - b,
                "percentage_change": (a - b) / abs(b) * 100 if b != 0 else None,
                "direction": direction,
                "percentage_defined": b != 0,
            }
        )
    return output


def patterns(kpis: list[dict], comps: list[dict]) -> list[dict]:
    if not comps:
        return []
    cp = {c["kpi_id"]: c for c in comps}
    out: list[dict] = []

    def add(kind: str, statement: str, refs: list[str]):
        out.append(
            {
                "pattern_id": f"PAT{len(out) + 1:02d}",
                "type": kind,
                "statement": statement,
                "supporting_refs": refs,
            }
        )

    dirs = {k: c["direction"] for k, c in cp.items()}
    conflicts = [("KPI01", "KPI05"), ("KPI01", "KPI06"), ("KPI05", "KPI06")]
    for a, b in conflicts:
        if {dirs[a], dirs[b]} == {"increase", "decrease"}:
            add(
                "conflicting_signal",
                f"{KPI_NAMES[int(a[-2:]) - 1]} and {KPI_NAMES[int(b[-2:]) - 1]} moved in opposite directions.",
                [cp[a]["comparison_id"], cp[b]["comparison_id"]],
            )
            break

    relevant = ["KPI01", "KPI04", "KPI05", "KPI06"]
    rises = [k for k in relevant if dirs[k] == "increase"]
    falls = [k for k in relevant if dirs[k] == "decrease"]
    min_kpis = limit_int("CONSISTENT_MIN_KPIS", 3)
    if len(rises) >= min_kpis and not falls:
        add(
            "consistent_growth",
            "Multiple sales indicators increased during the current period.",
            [cp[k]["comparison_id"] for k in rises],
        )
    if len(falls) >= min_kpis and not rises:
        add(
            "consistent_decline",
            "Multiple sales indicators decreased during the current period.",
            [cp[k]["comparison_id"] for k in falls],
        )

    # PROVISIONAL cancellation-pressure rule. Freeze before held-out benchmark.
    current_by_id = {k["id"]: k["value"] for k in kpis}
    gross = current_by_id["KPI01"]
    cancel = current_by_id["KPI02"]
    share = cancel / gross if gross > 0 else None
    prior_gross = cp["KPI01"]["comparison_value"]
    prior_cancel = cp["KPI02"]["comparison_value"]
    prior_share = prior_cancel / prior_gross if prior_gross > 0 else None
    increasing_pressure = (
        share is not None
        and prior_share is not None
        and cancel > prior_cancel
        and share > prior_share
    )
    if increasing_pressure:
        add(
            "cancellation_pressure",
            "Cancellation value and cancellation share both increased relative to the comparison period.",
            ["CMP01", "CMP02"],
        )

    if {dirs["KPI01"], dirs["KPI04"]} == {"increase", "decrease"}:
        add(
            "volume_value_divergence",
            "Gross Positive Sales Value and Units Sold moved in opposite directions.",
            ["CMP01", "CMP04"],
        )
    return out


def _dataset_bounds(df: pd.DataFrame) -> tuple[date | None, date | None]:
    valid = df.invoice_date.dropna()
    if valid.empty:
        return None, None
    return valid.min().date(), valid.max().date()


def _effective_coverage_days(period: Period, first: date, last: date) -> int:
    start = max(period.start, first)
    end = min(period.end, last)
    if end < start:
        return 0
    return (end - start).days + 1


def _context_text(condition: dict, kpi_name_by_id: dict[str, str]) -> str:
    kind = condition["type"]
    d = condition["details"]
    if kind == "zero_baseline":
        kpi_name = kpi_name_by_id.get(d.get("kpi_id", ""), d.get("kpi_id", "the KPI"))
        return f"Percentage change for {kpi_name} is undefined because the comparison baseline is zero."
    if kind == "missing_customer_id":
        return (
            "Customer-level interpretation is limited because "
            f'{d["missing_rate"] * 100:.1f}% of relevant records do not contain CustomerID.'
        )
    if kind == "partial_period":
        if d.get("actual_start") is None or d.get("actual_end") is None:
            return "The selected reporting period is incomplete because the available dataset does not cover that requested period."
        return (
            "The selected reporting period is incomplete because available data only covers "
            f'{d["actual_start"]} to {d["actual_end"]}.'
        )
    if kind == "unequal_period_coverage":
        return (
            "The current and comparison periods have unequal data coverage "
            f'({d["current_days"]} days versus {d["comparison_days"]} days), '
            "so direct comparison should be interpreted cautiously."
        )
    if kind == "sparse_evidence":
        return (
            "The selected analytical scope contains limited evidence "
            f'({d["row_count"]} rows and {d["invoice_count"]} invoices), '
            "so the results should be interpreted cautiously."
        )
    if kind == "non_c_negative_adjustment":
        return (
            f'{d["row_count"]} negative-quantity records are not marked as cancellation invoices '
            "and should not be interpreted as confirmed cancellations."
        )
    raise ValueError(f"Unknown reporting condition: {kind}")


def conditions(
    df_all: pd.DataFrame,
    current: pd.DataFrame,
    request: AnalyticsRequest,
    comps: list[dict],
) -> list[dict]:
    scope = request.scope
    out: list[dict] = []

    def add(kind: str, applies_to: list[str], message: str, details: dict[str, Any]):
        out.append(
            {
                "condition_id": f"RC{len(out) + 1:02d}",
                "type": kind,
                "severity": "warning",
                "applies_to": applies_to,
                "message": message,
                "details": details,
            }
        )

    for comp in comps:
        if not comp["percentage_defined"]:
            add(
                "zero_baseline",
                [comp["comparison_id"]],
                "Percentage change is undefined because the comparison baseline is zero.",
                {
                    "kpi_id": comp["kpi_id"],
                    "current_value": comp["current_value"],
                    "comparison_value": comp["comparison_value"],
                    "percentage_defined": False,
                },
            )

    sale, _, _, non_c = classify(current)
    eligible_rows = int(sale.sum())
    missing_customer_rows = int((sale & current.customer_id.isna()).sum())
    if missing_customer_rows > 0:
        missing_rate = missing_customer_rows / eligible_rows if eligible_rows else 0.0
        add(
            "missing_customer_id",
            ["KPI06"],
            "Customer-level interpretation is limited because some relevant records do not contain CustomerID.",
            {
                "eligible_rows": eligible_rows,
                "missing_customer_rows": missing_customer_rows,
                "missing_rate": missing_rate,
                "coverage_rate": 1.0 - missing_rate,
            },
        )

    first, last = _dataset_bounds(df_all)
    if first is not None and last is not None:
        periods_to_check = [("scope.analysis_period", scope.analysis_period)]
        if scope.comparison_enabled and scope.comparison_period is not None:
            periods_to_check.append(("scope.comparison_period", scope.comparison_period))
        for ref, period in periods_to_check:
            if period.start < first or period.end > last:
                actual_start = max(period.start, first)
                actual_end = min(period.end, last)
                has_overlap = actual_end >= actual_start
                add(
                    "partial_period",
                    [ref],
                    "The selected reporting period is only partially covered by the available data.",
                    {
                        "requested_start": str(period.start),
                        "requested_end": str(period.end),
                        "actual_start": str(actual_start) if has_overlap else None,
                        "actual_end": str(actual_end) if has_overlap else None,
                    },
                )

        if scope.comparison_enabled and scope.comparison_period is not None:
            current_days = _effective_coverage_days(scope.analysis_period, first, last)
            comparison_days = _effective_coverage_days(scope.comparison_period, first, last)
            if current_days != comparison_days:
                add(
                    "unequal_period_coverage",
                    ["scope.analysis_period", "scope.comparison_period"],
                    "The current and comparison periods have different data coverage.",
                    {
                        "current_days": current_days,
                        "comparison_days": comparison_days,
                        "like_for_like": False,
                    },
                )

    invoice_count = int(current.loc[sale, "invoice_no"].nunique())
    row_limit = limit_int("SPARSE_ROW_THRESHOLD", 5)
    invoice_limit = limit_int("SPARSE_INVOICE_THRESHOLD", 3)
    if len(current) < row_limit or invoice_count < invoice_limit:
        add(
            "sparse_evidence",
            ["scope"],
            "The selected scope contains limited evidence and should be interpreted cautiously.",
            {
                "row_count": len(current),
                "invoice_count": invoice_count,
                "threshold": {"min_rows": row_limit, "min_invoices": invoice_limit},
            },
        )

    if non_c.any():
        adjustment_value = float((current.loc[non_c, "quantity"] * current.loc[non_c, "unit_price"]).abs().sum())
        add(
            "non_c_negative_adjustment",
            ["KPI03"],
            "Negative-quantity transactions that are not marked as cancellation invoices are present.",
            {"row_count": int(non_c.sum()), "adjustment_value": adjustment_value},
        )
    return out


def _expected_fact(ref: str, obj: dict, index: int) -> dict:
    if ref.startswith("KPI"):
        statement = f'{obj["name"]} was {obj["value"]:,.2f} {obj["unit"]} in the selected period.'
        kind = "kpi"
    elif ref.startswith("CMP"):
        pct = (
            f'{obj["percentage_change"]:+.2f}%'
            if obj["percentage_defined"]
            else "undefined percentage change because the comparison baseline is zero"
        )
        statement = (
            f'{obj["kpi_id"]} changed from {obj["comparison_value"]:,.2f} '
            f'to {obj["current_value"]:,.2f}; {pct}.'
        )
        kind = "comparison"
    else:
        statement = obj["statement"]
        kind = "derived_pattern"
    return {
        "fact_id": f"EF{index:02d}",
        "fact_type": kind,
        "statement": statement,
        "supporting_refs": [ref],
        "importance": "high",
    }


def _qualification(condition: dict, index: int) -> dict:
    kind = condition["type"]
    d = condition["details"]
    if kind == "zero_baseline":
        requirement = "The summary must state that percentage change is undefined."
        interpretation = "Absolute change and direction may be reported, but percentage growth must not be reported."
    elif kind == "missing_customer_id":
        requirement = "The summary must qualify customer-level interpretation because some relevant records lack CustomerID."
        interpretation = "Customer counts refer only to identifiable purchasing customers and must not be generalized to all customers."
    elif kind == "partial_period":
        requirement = "The summary must indicate that the selected reporting period is incomplete."
        interpretation = "Interpret period totals cautiously because the requested period extends outside available data coverage."
    elif kind == "unequal_period_coverage":
        requirement = "The summary must qualify that current and comparison periods do not have like-for-like coverage."
        interpretation = "Direct period comparison should be interpreted cautiously because effective coverage lengths differ."
    elif kind == "sparse_evidence":
        requirement = "The summary must qualify that the selected scope contains limited evidence."
        interpretation = "Avoid strong generalization from a sparse scope."
    elif kind == "non_c_negative_adjustment":
        requirement = "The summary must not classify non-C negative-quantity records as confirmed cancellations."
        interpretation = "These rows affect signed transaction value but their cancellation status is not confirmed."
    else:
        raise ValueError(kind)
    return {
        "qualification_id": f"Q{index:02d}",
        "trigger_condition_ref": condition["condition_id"],
        "requirement_type": CONTEXT_TYPE[kind],
        "requirement": requirement,
        "expected_interpretation": interpretation,
    }


def make_snapshot(
    df: pd.DataFrame,
    request: AnalyticsRequest,
    dataset_meta: dict,
    snapshot_id: str,
    created_at: str,
) -> AnalyticalSnapshot:
    scope = request.scope
    current = filter_scope(df, scope.analysis_period, scope.filters.country, scope.filters.product)
    previous = (
        filter_scope(df, scope.comparison_period, scope.filters.country, scope.filters.product)
        if scope.comparison_enabled and scope.comparison_period is not None
        else None
    )

    kpis = compute_kpis(current)
    comparisons = compare(kpis, compute_kpis(previous)) if previous is not None else []
    derived_patterns = patterns(kpis, comparisons)
    reporting_conditions = conditions(df, current, request, comparisons)

    name_by_id = {k["id"]: k["name"] for k in kpis}
    derived_context = [
        {
            "context_id": f"CTX{i:02d}",
            "source_condition_ref": c["condition_id"],
            "type": CONTEXT_TYPE[c["type"]],
            "text": _context_text(c, name_by_id),
            "verified": True,
        }
        for i, c in enumerate(reporting_conditions, 1)
    ]

    evidence: list[dict] = []
    for kpi in kpis:
        evidence.append(
            {
                "evidence_id": f"E{len(evidence) + 1:03d}",
                "type": "kpi",
                "supports_refs": [kpi["id"]],
                "source_refs": [kpi["id"]],
                "display_value": f'{kpi["value"]:,.2f} {kpi["unit"]}',
                "description": f'{kpi["name"]} for the selected analysis period.',
            }
        )
    for comp in comparisons:
        display = (
            f'{comp["percentage_change"]:+.2f}%'
            if comp["percentage_defined"]
            else "percentage undefined (zero baseline)"
        )
        evidence.append(
            {
                "evidence_id": f"E{len(evidence) + 1:03d}",
                "type": "comparison",
                "supports_refs": [comp["comparison_id"]],
                "source_refs": [comp["comparison_id"]],
                "display_value": display,
                "description": (
                    f'{comp["kpi_id"]} current {comp["current_value"]}, '
                    f'comparison {comp["comparison_value"]}.'
                ),
            }
        )
    for pattern in derived_patterns:
        evidence.append(
            {
                "evidence_id": f"E{len(evidence) + 1:03d}",
                "type": "derived_pattern",
                "supports_refs": [pattern["pattern_id"]],
                "source_refs": pattern["supporting_refs"],
                "display_value": None,
                "description": pattern["statement"],
            }
        )

    ref_index = (
        {x["id"]: x for x in kpis}
        | {x["comparison_id"]: x for x in comparisons}
        | {x["pattern_id"]: x for x in derived_patterns}
    )
    target_refs = request.scenario.target_refs if request.scenario else []
    invalid = [ref for ref in target_refs if ref not in ref_index]
    if invalid:
        raise HTTPException(status_code=422, detail={"code": "INVALID_TARGET_REFS", "refs": invalid})
    expected_facts = [
        _expected_fact(ref, ref_index[ref], i)
        for i, ref in enumerate(dict.fromkeys(target_refs), 1)
    ]
    required_qualifications = [
        _qualification(condition, i)
        for i, condition in enumerate(reporting_conditions, 1)
    ]

    forbidden_types = [
        "causal_explanation",
        "future_prediction",
        "profitability_claim",
        "customer_motivation",
    ]
    if scope.filters.country or scope.filters.product:
        forbidden_types.append("scope_generalization")
    forbidden_claim_types = [
        {"type": kind, "description": FORBIDDEN_DESCRIPTIONS[kind]}
        for kind in forbidden_types
    ]

    snapshot = {
        "snapshot_id": snapshot_id,
        "dataset_id": request.dataset_id,
        "schema_version": "1.0",
        "scope": scope.model_dump(mode="json"),
        "analytical_results": {
            "kpis": kpis,
            "comparisons": comparisons,
            "derived_patterns": derived_patterns,
        },
        "interpretation": {
            "reporting_conditions": reporting_conditions,
            "context": {"derived": derived_context, "user_provided": None},
        },
        "grounding": {"evidence": evidence},
        "evaluation_reference": {
            "expected_facts": expected_facts,
            "required_qualifications": required_qualifications,
            "forbidden_claim_types": forbidden_claim_types,
        },
        "provenance": {
            "dataset_hash": dataset_meta.get("sha256"),
            "preprocessing_version": "v1",
            "kpi_dictionary_version": "v1.1",
            "rulebook_version": "v1",
            "scenario_id": request.scenario.scenario_id if request.scenario else None,
            "created_at": created_at,
            "metadata": {
                "thresholds_provisional": {
                    "sparse_row_threshold": limit_int("SPARSE_ROW_THRESHOLD", 5),
                    "sparse_invoice_threshold": limit_int("SPARSE_INVOICE_THRESHOLD", 3),
                    "consistent_min_kpis": limit_int("CONSISTENT_MIN_KPIS", 3),
                    "cancellation_pressure_rule": "cancellation_value_and_share_both_increase",
                },
                "target_refs": target_refs,
            },
        },
    }
    return AnalyticalSnapshot.model_validate(snapshot)
