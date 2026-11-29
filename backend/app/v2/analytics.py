"""Deterministic views over frozen sources; never imports evaluator records."""
from __future__ import annotations

import hashlib
import json
import math
import calendar
from datetime import datetime, timezone

import pandas as pd
from fastapi import HTTPException

from ..analytics import compute_kpis, compare, conditions, filter_scope
from ..schemas import AnalyticsRequest as LegacyRequest
from ..storage import base_dir, get_dataset, get_json, new_id, put_json
from .schemas import AnalyticsRequest, FrozenScope, Preparation


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, default=str).encode()).hexdigest()


def source_digest(dataset_id):
    # Resolve/validate the ID through the storage layer before touching its file.
    get_json("dataset_meta", dataset_id)
    return hashlib.sha256((base_dir() / "datasets" / f"{dataset_id}.csv").read_bytes()).hexdigest()


def frozen_source(snapshot):
    ident = snapshot["identity"]
    if source_digest(ident["dataset_id"]) != snapshot["provenance"]["processed_source_hash"]:
        raise HTTPException(409, detail={"code": "FROZEN_SOURCE_CHANGED"})
    return get_dataset(ident["dataset_id"])


def make_view(df, scope: FrozenScope, prep: Preparation, *, period=None, operation="aggregate_kpi", source_hash=None):
    if prep.group_by not in scope.permitted_groupings:
        raise HTTPException(422, detail={"code": "GROUPING_NOT_PERMITTED"})
    selected_period = period or scope.analysis_period
    subset = filter_scope(df, selected_period, scope.filters.country, scope.filters.product)
    rows = []

    def row(part, group, label):
        values = {k["id"]: k["value"] for k in compute_kpis(part) if k["id"] in prep.kpi_ids}
        if not all(math.isfinite(value) for value in values.values()):
            raise HTTPException(422, detail={"code": "NON_FINITE_ANALYTICAL_RESULT"})
        rows.append({"group": group, "period": label, "row_count": len(part), **values})

    label = selected_period.model_dump(mode="json")
    if prep.group_by == "none":
        row(subset, "all", label)
    elif prep.group_by == "month":
        for month in pd.period_range(selected_period.start, selected_period.end, freq="M"):
            start, end = max(selected_period.start, month.start_time.date()), min(selected_period.end, month.end_time.date())
            part = subset[subset.invoice_date.dt.date.between(start, end)]
            row(part, str(month), {"start": str(start), "end": str(end)})
    else:
        col = "country" if prep.group_by == "country" else "stock_code"
        for key, part in subset.groupby(col, dropna=False, sort=True):
            row(part, None if pd.isna(key) else str(key), label)
    if len(rows) > 1000:
        raise HTTPException(422, detail={"code": "VIEW_TOO_LARGE", "message": "Narrow scope: maximum 1000 groups; no rows silently omitted."})
    body = {"group_by": prep.group_by, "kpi_ids": prep.kpi_ids, "rows": rows}
    result_hash = digest(body)
    ref = "view_" + digest({"scope": scope.model_dump(mode="json"), "body": body, "source": source_hash})[:16]
    return {"view_ref": ref, **body, "provenance": {
        "dataset_hash": source_hash, "calculation_version": "kpi-v1.1",
        "operation_version": "views-v2.0", "operation": operation,
        "scope": scope.model_dump(mode="json"), "period": label, "result_hash": result_hash,
    }}


def comparison_view(df, scope, kpi_ids, source_hash):
    if not scope.comparison_enabled:
        raise HTTPException(422, detail={"code": "COMPARISON_NOT_AUTHORIZED"})
    frames = [filter_scope(df, p, scope.filters.country, scope.filters.product)
              for p in [scope.analysis_period, scope.comparison_period]]
    rows = [x for x in compare(*[compute_kpis(x) for x in frames]) if x["kpi_id"] in kpi_ids]
    body = {"group_by": "comparison", "kpi_ids": kpi_ids, "rows": rows}
    return {"view_ref": "view_" + digest([body, scope.model_dump(mode="json"), source_hash])[:16], **body,
            "provenance": {"dataset_hash": source_hash, "calculation_version": "kpi-v1.1",
                           "operation_version": "views-v2.0", "operation": "compare_periods",
                           "scope": scope.model_dump(mode="json"), "result_hash": digest(body)}}


def requests_daily_rates(scenario):
    """Authorize this calculation from the question, never from evaluator labels."""
    return "per calendar day" in scenario.get("question", "").casefold()


def enforce_casebook_local_provider(snapshot, provider):
    """This zero-API-budget cohort must never silently use a hosted provider."""
    case_ids = {f"D{i:02}" for i in range(1, 11)} | {f"H{i:02}" for i in range(1, 7)}
    is_casebook = (snapshot.get("identity", {}).get("scenario_id") in case_ids
                   or snapshot.get("generation_scenario", {}).get("scenario_id") in case_ids
                   or snapshot.get("provenance", {}).get("catalogue", {}).get("version") == "retail-ii-casebook16-v1")
    if is_casebook and getattr(provider, "name", None) not in {"local_gguf", "mock"}:
        raise HTTPException(409, detail={"code": "CASEBOOK16_LOCAL_PROVIDER_REQUIRED",
            "message": "This cohort permits local_gguf only (mock for CPU tests). No hosted API request was made."})


def daily_comparison_view(df, scope, kpi_ids, source_hash):
    """Compare unrounded totals divided by inclusive calendar days, including zero-sale days."""
    if not scope.comparison_enabled:
        raise HTTPException(422, detail={"code": "COMPARISON_NOT_AUTHORIZED"})
    totals = comparison_view(df, scope, kpi_ids, source_hash)
    current_days = (scope.analysis_period.end - scope.analysis_period.start).days + 1
    prior_days = (scope.comparison_period.end - scope.comparison_period.start).days + 1
    units = {"KPI01": "GBP", "KPI02": "GBP", "KPI03": "GBP",
             "KPI04": "units", "KPI05": "invoices", "KPI06": "identified_customers"}
    rows = []
    for item in totals["rows"]:
        a, b = item["current_value"] / current_days, item["comparison_value"] / prior_days
        rows.append({"kpi_id": item["kpi_id"], "measure": "per_calendar_day",
                     "unit": units[item["kpi_id"]] + "/calendar_day",
                     "current_total": item["current_value"], "comparison_total": item["comparison_value"],
                     "current_calendar_days": current_days, "comparison_calendar_days": prior_days,
                     "current_value": a, "comparison_value": b, "absolute_change": a-b,
                     "percentage_change": (a-b) / abs(b) * 100 if b else None,
                     "percentage_defined": b != 0,
                     "direction": "increase" if a > b else "decrease" if a < b else "unchanged"})
    body = {"group_by": "daily_comparison", "kpi_ids": list(kpi_ids), "rows": rows}
    return {"view_ref": "view_" + digest([body, scope.model_dump(mode="json"), source_hash])[:16], **body,
            "provenance": {"dataset_hash": source_hash, "calculation_version": "daily-rates-v1",
                           "operation_version": "views-v2.1-calendar-day-rates", "operation": "compare_daily_rates",
                           "scope": scope.model_dump(mode="json"), "input_ref": totals["view_ref"],
                           "denominator": "Inclusive calendar days, including days with zero observed sales.",
                           "rounding": "Divide unrounded totals; compute changes before display rounding.",
                           "result_hash": digest(body)}}


def quality_signals(df, scope, dataset_id, kpi_ids):
    current = filter_scope(df, scope.analysis_period, scope.filters.country, scope.filters.product)
    comps = comparison_view(df, scope, kpi_ids, None)["rows"] if scope.comparison_enabled else []
    request = LegacyRequest(dataset_id=dataset_id, scope=scope.legacy())
    result = conditions(df, current, request, comps)
    # Publish observed source facts equally to every baseline. These records are
    # not the evaluator's QL applicability labels or expected-answer inventory.
    if "KPI06" not in kpi_ids:
        result = [r for r in result if r["type"] != "missing_customer_id"]
    from ..analytics import classify
    def add(kind, applies_to, details, message):
        used_ids = {row["condition_id"] for row in result}
        next_number = len(result) + 1
        while f"RC{next_number:02d}" in used_ids:
            next_number += 1
        result.append({"condition_id": f"RC{next_number:02d}", "type": kind,
                       "severity": "info", "applies_to": applies_to, "message": message, "details": details})
    bounds = df.invoice_date.dropna()
    if not bounds.empty:
        add("source_coverage", ["scope"], {"dataset_start": str(bounds.min().date()),
            "dataset_end": str(bounds.max().date())}, "Observed first and last transaction dates in the source.")
    periods = [("current", scope.analysis_period)]
    if scope.comparison_enabled:
        periods.append(("comparison", scope.comparison_period))
    for name, period in periods:
        part = filter_scope(df, period, scope.filters.country, scope.filters.product)
        sale, cancellation, _, _ = classify(part)
        detail = {"period_role": name, "period": period.model_dump(mode="json"),
                  "source_rows": len(part), "eligible_sale_rows": int(sale.sum()),
                  "cancellation_rows": int(cancellation.sum())}
        if "KPI06" in kpi_ids:
            missing = int((sale & part.customer_id.isna()).sum())
            detail.update(missing_id_sale_rows=missing,
                          missing_id_sale_line_rate=missing / int(sale.sum()) if sale.any() else None,
                          rate_denominator="Eligible sale lines, not buyers.")
        add("period_source_counts", ["scope"] + (["KPI06"] if "KPI06" in kpi_ids else []), detail,
            "Observed source and eligible-line counts for this period and filters.")
    if ("month" in scope.permitted_groupings and scope.analysis_period.start.day == 1 and
            scope.analysis_period.end.day < calendar.monthrange(scope.analysis_period.end.year, scope.analysis_period.end.month)[1]):
        add("last_calendar_month_coverage", ["scope.analysis_period"],
            {"last_month": scope.analysis_period.end.strftime("%Y-%m"),
             "observed_scope_end": str(scope.analysis_period.end),
             "calendar_month_end": str(scope.analysis_period.end.replace(day=calendar.monthrange(scope.analysis_period.end.year, scope.analysis_period.end.month)[1]))},
            "The scope ends before the last calendar month is complete; use the actual date range.")
    return result


def prepared_views(snapshot, df):
    scope = FrozenScope.model_validate(snapshot["frozen_scope"])
    prep = Preparation.model_validate(snapshot["analytical_primitives"]["preparation"])
    views = [make_view(df, scope, prep, source_hash=snapshot["identity"]["dataset_hash"])]
    if scope.comparison_enabled:
        views.append(make_view(df, scope, prep, period=scope.comparison_period, source_hash=snapshot["identity"]["dataset_hash"]))
    if scope.comparison_enabled and requests_daily_rates(snapshot["generation_scenario"]):
        views.append(daily_comparison_view(df, scope, prep.kpi_ids, snapshot["identity"]["dataset_hash"]))
    return views


def create_snapshot(request: AnalyticsRequest, *, materialize=True, catalogue_binding=None):
    spec = request.generation_scenario
    scope, prep = spec.scope, spec.preparation
    if prep.group_by not in scope.permitted_groupings:
        raise HTTPException(422, detail={"code": "GROUPING_NOT_PERMITTED"})
    df = get_dataset(request.dataset_id) if materialize else None
    meta = get_json("dataset_meta", request.dataset_id)
    source_hash = source_digest(request.dataset_id)
    views = [make_view(df, scope, prep, source_hash=meta["sha256"])] if materialize else []
    if materialize and scope.comparison_enabled:
        views.append(make_view(df, scope, prep, period=scope.comparison_period, source_hash=meta["sha256"]))
        if requests_daily_rates(spec.model_dump(mode="json")):
            views.append(daily_comparison_view(df, scope, prep.kpi_ids, meta["sha256"]))
    snapshot_id = new_id("snap")
    scenario = spec.model_dump(mode="json")
    scenario.update(snapshot_id=snapshot_id, analytical_source_refs=[v["view_ref"] for v in views])
    snapshot = {
        "identity": {"snapshot_id": snapshot_id, "dataset_id": request.dataset_id,
                     "dataset_hash": meta["sha256"], "scenario_id": spec.scenario_id,
                     "question_id": spec.question_id, "schema_version": "2.0",
                     "kpi_dictionary_version": "v1.1", "preprocessing_version": "v1"},
        "generation_scenario": scenario,
        "frozen_scope": scope.model_dump(mode="json"),
        "analytical_primitives": {"preparation": prep.model_dump(mode="json"), "materialization": "prepared" if materialize else "deferred"},
        "queryable_views": views,
        "data_quality": quality_signals(df, scope, request.dataset_id, prep.kpi_ids) if materialize else [],
        "provenance": {"created_at": datetime.now(timezone.utc).isoformat(),
                       "processed_source_hash": source_hash, "preparation_version": prep.version},
    }
    if catalogue_binding:
        snapshot["provenance"]["catalogue"] = catalogue_binding
    snapshot["provenance"]["snapshot_hash"] = digest(snapshot)
    put_json("snapshots_v2", snapshot_id, snapshot)
    return snapshot


def load_snapshot(snapshot_id):
    snap = get_json("snapshots_v2", snapshot_id)
    expected = snap["provenance"].pop("snapshot_hash")
    if digest(snap) != expected:
        raise HTTPException(409, detail={"code": "SNAPSHOT_CHANGED"})
    snap["provenance"]["snapshot_hash"] = expected
    return snap
