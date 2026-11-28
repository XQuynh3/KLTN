"""Generation-only scenario definitions, independent of prepared experiments/gold."""
from copy import deepcopy
import json
from pathlib import Path
from fastapi import HTTPException
from .analytics import digest
from .schemas import GenerationScenario

VERSION = "scenario-catalogue-v4-casebook16"


def _spec(sid, question, kind, goal, start="2011-03-01", end="2011-03-31", comparison=False,
          group="none", kpis=None, comparison_start="2011-02-01", comparison_end="2011-02-28"):
    scope = {"analysis_period": {"start": start, "end": end}, "comparison_enabled": comparison,
             "filters": {"country": None, "product": None}, "permitted_groupings": ["none", "month", "country", "product"]}
    if comparison:
        scope["comparison_period"] = {"start": comparison_start, "end": comparison_end}
    return GenerationScenario.model_validate({"scenario_id": sid, "question_id": "Q00" + sid[-1],
        "question": question, "question_type": kind, "role_goal": goal, "scope": scope,
        "preparation": {"kpi_ids": kpis or ["KPI01"], "group_by": group}}).model_dump(mode="json")


SPECS = [
    _spec("S01", "Provide a factual overview of retail sales performance for March 2011.", "overview", "Obtain a factual single-period sales overview.", kpis=["KPI01", "KPI04", "KPI05"]),
    _spec("S02", "How did retail sales performance change from February 2011 to March 2011?", "comparison", "Understand changes between the two periods.", comparison=True, kpis=["KPI01", "KPI04", "KPI05"]),
    _spec("S03", "What was the monthly Gross Positive Sales Value trend during Q1 2011?", "trend", "Understand monthly movement across the quarter.", start="2011-01-01", group="month"),
    _spec("S04", "Which three countries generated the highest Gross Positive Sales Value in March 2011?", "ranking", "Identify leading countries by sales value.", group="country"),
    _spec("S05", "Did Gross Positive Sales Value and Units Sold move in the same direction over the selected comparison periods?",
          "mixed_signal", "Determine whether value and volume movements agree.",
          start="2011-01-01", end="2011-01-30", comparison=True, comparison_start="2010-12-02",
          comparison_end="2010-12-31", kpis=["KPI01", "KPI04"]),
]


def catalogue():
    entries = [{**deepcopy(s), "preparable": True, "scope_locked": True} for s in SPECS]
    # Generation-only definitions. No EF/QL, weights, grades or evaluator labels.
    casebook_path = Path(__file__).with_name("casebook16_generation_specs.json")
    if casebook_path.is_file():
        for item in json.loads(casebook_path.read_text(encoding="utf-8")):
            entry = {**deepcopy(item["generation_scenario"]), "preparable": not item["hold_generation"], "scope_locked": True}
            if item["hold_generation"]:
                entry["unavailable_reason"] = "HELD-OUT candidate: exposure audit and final protocol freeze are pending."
            entries.append(entry)
    return {"catalogue_version": VERSION, "catalogue_hash": digest(entries), "scenarios": entries}


def resolve(scenario_id, catalogue_hash):
    current = catalogue()
    if catalogue_hash != current["catalogue_hash"]:
        raise HTTPException(409, detail={"code": "CATALOGUE_CHANGED", "message": "Reload the scenario catalogue."})
    scenario = next((s for s in current["scenarios"] if s["scenario_id"] == scenario_id), None)
    if not scenario:
        raise HTTPException(404, detail={"code": "UNKNOWN_SCENARIO"})
    if not scenario["preparable"]:
        raise HTTPException(409, detail={"code": "SCENARIO_SCOPE_PENDING", "message": scenario["unavailable_reason"]})
    return GenerationScenario.model_validate({k: v for k, v in scenario.items() if k not in {"preparable", "scope_locked"}})
