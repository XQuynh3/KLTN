"""Controlled B1/B2/B3/M1 projections and reproducible generation runs."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from .schemas import AnalyticalSnapshot, SummaryScope, UserProvidedContext
from .storage import new_id, put_json
from .providers.registry import get_provider

PROMPT_VERSION = "v1"
BASE_INSTRUCTION = """You are a retail analytics reporting assistant.
Write a concise factual summary using only the analytical input provided.
Do not invent facts or calculate authoritative values that are not explicitly provided.
Preserve the selected reporting scope, periods, filters, and units.
Do not infer causes, future predictions, profitability, customer motives, or broader scope than supplied.
Return JSON only using this shape:
{
  \"summary\": \"...\",
  \"claims\": [
    {\"text\": \"...\", \"supporting_refs\": [\"KPI01\"]}
  ]
}
Each supporting_refs value must be an ID visible in the supplied generation input.
"""

METHOD_INSTRUCTION = {
    "B1": "Use the supplied scope, KPI values, and comparisons. Select and interpret the most relevant facts without adding outside information.",
    "B2": "Use the supplied scope, KPI values, comparisons, derived patterns, and evidence. Keep claims grounded in visible references.",
    "B3": "Use the supplied scope, KPI values, comparisons, reporting conditions, and verified derived context. Explicitly qualify limitations when relevant.",
    "M1": "Use the supplied scope, KPI values, comparisons, derived patterns, evidence, reporting conditions, and verified derived context. Keep claims grounded and qualified.",
}


def _as_dict(snapshot: AnalyticalSnapshot | dict) -> dict:
    if isinstance(snapshot, AnalyticalSnapshot):
        return snapshot.model_dump(mode="json")
    return snapshot


def _filter_single_kpi(snapshot: dict, kpi_id: str, use_evidence: bool, use_context: bool) -> tuple[list, list, list, list, list]:
    results = snapshot["analytical_results"]
    kpis = [k for k in results["kpis"] if k["id"] == kpi_id]
    comparisons = [c for c in results["comparisons"] if c["kpi_id"] == kpi_id]
    visible_ids = {kpi_id} | {c["comparison_id"] for c in comparisons}

    patterns = []
    if use_evidence:
        patterns = [
            p for p in results["derived_patterns"]
            if visible_ids.intersection(set(p["supporting_refs"]))
        ]
        visible_ids.update(p["pattern_id"] for p in patterns)

    evidence = []
    if use_evidence:
        evidence = [
            e for e in snapshot["grounding"]["evidence"]
            if set(e["supports_refs"]).intersection(visible_ids)
        ]

    conditions = []
    contexts = []
    if use_context:
        all_conditions = snapshot["interpretation"]["reporting_conditions"]
        conditions = [
            c for c in all_conditions
            if kpi_id in c["applies_to"]
            or any(comp["comparison_id"] in c["applies_to"] for comp in comparisons)
            or "scope" in c["applies_to"]
            or "scope.analysis_period" in c["applies_to"]
            or "scope.comparison_period" in c["applies_to"]
        ]
        condition_ids = {c["condition_id"] for c in conditions}
        contexts = [
            c for c in snapshot["interpretation"]["context"]["derived"]
            if c["source_condition_ref"] in condition_ids
        ]
    return kpis, comparisons, patterns, evidence, conditions, contexts


def project(snapshot: AnalyticalSnapshot | dict, method: str, summary_scope: SummaryScope) -> dict[str, Any]:
    if method not in {"B1", "B2", "B3", "M1"}:
        raise ValueError("Unknown method")
    snap = _as_dict(snapshot)
    use_evidence = method in {"B2", "M1"}
    use_context = method in {"B3", "M1"}

    if summary_scope.type == "single_kpi":
        kpis, comparisons, patterns, evidence, conditions, contexts = _filter_single_kpi(
            snap, summary_scope.kpi_id, use_evidence, use_context
        )
    else:
        kpis = snap["analytical_results"]["kpis"]
        comparisons = snap["analytical_results"]["comparisons"]
        patterns = snap["analytical_results"]["derived_patterns"] if use_evidence else []
        evidence = snap["grounding"]["evidence"] if use_evidence else []
        conditions = snap["interpretation"]["reporting_conditions"] if use_context else []
        contexts = snap["interpretation"]["context"]["derived"] if use_context else []

    output: dict[str, Any] = {
        "scope": snap["scope"],
        "kpis": kpis,
        "comparisons": comparisons,
    }
    if use_evidence:
        output["derived_patterns"] = patterns
        output["evidence"] = evidence
    if use_context:
        output["reporting_conditions"] = conditions
        output["derived_context"] = contexts
    return output


def build_prompt(method: str, generation_input: dict) -> str:
    return (
        BASE_INSTRUCTION
        + f"\nMethod: {method}\n"
        + METHOD_INSTRUCTION[method]
        + "\n\nGeneration input:\n"
        + json.dumps(generation_input, ensure_ascii=False, indent=2)
    )


def _validate_claim_refs(payload: dict, claims: list[dict]) -> None:
    visible: set[str] = set()
    visible.update(k["id"] for k in payload.get("kpis", []))
    visible.update(c["comparison_id"] for c in payload.get("comparisons", []))
    visible.update(p["pattern_id"] for p in payload.get("derived_patterns", []))
    visible.update(e["evidence_id"] for e in payload.get("evidence", []))
    visible.update(c["condition_id"] for c in payload.get("reporting_conditions", []))
    visible.update(c["context_id"] for c in payload.get("derived_context", []))
    visible.update(c["source_condition_ref"] for c in payload.get("derived_context", []))

    invalid = sorted({ref for claim in claims for ref in claim.get("supporting_refs", []) if ref not in visible})
    if invalid:
        raise HTTPException(status_code=502, detail={"code": "INVALID_MODEL_REFERENCES", "refs": invalid})


def generate(
    snapshot: AnalyticalSnapshot | dict,
    method: str,
    summary_scope: SummaryScope,
    user_context: str | None = None,
    benchmark_run_id: str | None = None,
) -> dict:
    snap = _as_dict(snapshot)
    payload = project(snap, method, summary_scope)

    # Interactive context is stored separately and deliberately excluded from the main benchmark.
    user_context_record = None
    if user_context is not None and user_context.strip():
        user_context_record = UserProvidedContext(
            context_id=new_id("uctx"), text=user_context.strip(), verified=False
        ).model_dump()

    prompt = build_prompt(method, payload)
    provider_result = get_provider().generate(prompt, payload)
    _validate_claim_refs(payload, provider_result.claims)

    run_id = new_id("run")
    record = {
        "run_id": run_id,
        "snapshot_id": snap["snapshot_id"],
        "benchmark_run_id": benchmark_run_id,
        "method": method,
        "summary_scope": summary_scope.model_dump(),
        "provider": provider_result.provider,
        "model": provider_result.model,
        "generation_config": provider_result.generation_config,
        "prompt_version": PROMPT_VERSION,
        "prompt": prompt,
        "generation_input": payload,
        "raw_output": provider_result.raw_output,
        "summary": provider_result.summary,
        "claims": provider_result.claims,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    if user_context_record is not None:
        record["user_context"] = user_context_record
    put_json("runs", run_id, record)
    return record

