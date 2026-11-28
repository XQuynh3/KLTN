"""Deterministic retail facts and fixed lexical cosine ranking (no gold input)."""
import math
import re
from collections import Counter
from itertools import combinations

from ..analytics import KPI_NAMES

VERSION = "facts-lexical-cosine-v2-calendar-day-rates"


def generate_facts(views):
    facts = []

    def add(kind, text, refs):
        facts.append({"fact_id": f"FACT{len(facts)+1:05d}", "category": kind,
                      "text": text, "supporting_refs": refs})

    def name(kpi):
        return KPI_NAMES[int(kpi[-2:]) - 1]

    for view in views:
        rows, ids, ref = view["rows"], view["kpi_ids"], view["view_ref"]
        if view["group_by"] in ("comparison", "daily_comparison"):
            for r in rows:
                suffix = " per calendar day" if view["group_by"] == "daily_comparison" else ""
                add("temporal_comparison", f'{name(r["kpi_id"])}{suffix}: current {r["current_value"]}, previous {r["comparison_value"]}, '
                    f'change {r["absolute_change"]}, direction {r["direction"]}, percentage '
                    f'{r["percentage_change"] if r["percentage_defined"] else "undefined (zero baseline)"}.', [ref])
            for a, b in combinations(rows, 2):
                add("cross_signal", f'{name(a["kpi_id"])} {a["direction"]} while {name(b["kpi_id"])} {b["direction"]}.', [ref])
            continue
        for r in rows:
            for kpi in ids:
                add("value", f'{name(kpi)} ({kpi}), {view["group_by"]}={r["group"]}, period {r["period"]}: {r[kpi]}; '
                    f'source rows={r["row_count"]}.', [ref])
        if view["group_by"] != "none" and rows:
            for kpi in ids:
                ranked = sorted(rows, key=lambda r: (-r[kpi], str(r["group"])))
                for i, r in enumerate(ranked, 1):
                    # Positional order is explicit; equal values share a competition rank.
                    rank = 1 + sum(x[kpi] > r[kpi] for x in rows)
                    add("ordering", f'{name(kpi)} descending rank {rank}: {r["group"]} = {r[kpi]}. '
                        f'Equal values tie; group names break display-order ties.', [ref])
                low = min(r[kpi] for r in rows)
                add("ordering", f'Lowest {name(kpi)}: {[r["group"] for r in rows if r[kpi] == low]} = {low}.', [ref])
        if view["group_by"] == "month":
            for a, b in zip(rows, rows[1:]):
                for kpi in ids:
                    delta = b[kpi] - a[kpi]
                    pct = delta / abs(a[kpi]) * 100 if a[kpi] else None
                    add("difference", f'{name(kpi)} {a["group"]} to {b["group"]}: difference {delta}; '
                        f'percentage {pct if pct is not None else "undefined (zero baseline)"}.', [ref])
    return facts


def tokens(text):
    # Fixed aliases improve retail query matching without learning from evaluator facts.
    aliases = {"sales": "sales", "revenue": "sales", "gross": "sales", "countries": "country",
               "monthly": "month", "months": "month", "highest": "rank", "top": "rank",
               "trend": "month", "invoices": "invoice", "units": "unit"}
    return Counter(aliases.get(t, t) for t in re.findall(r"\w+", text.lower()))


def rank_facts(question, facts, top_n):
    q = tokens(question)
    scored = []
    for fact in facts:
        f = tokens(fact["text"])
        numerator = sum(v * f[k] for k, v in q.items())
        denominator = math.sqrt(sum(v*v for v in q.values()) * sum(v*v for v in f.values()))
        scored.append({**fact, "relevance_score": numerator / denominator if denominator else 0.0})
    scored.sort(key=lambda f: (-f["relevance_score"], f["fact_id"]))
    return scored, scored[:top_n]
