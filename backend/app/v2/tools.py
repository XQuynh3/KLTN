"""Constrained analytical runtime. All tables are derived from the frozen source."""
from copy import deepcopy

from fastapi import HTTPException

from .analytics import digest, make_view, comparison_view, daily_comparison_view, requests_daily_rates
from .schemas import AggregateArgs, FilterArgs, FinishArgs, FrozenScope, Preparation, RankArgs

ARGUMENTS = {"filter_scope": FilterArgs, "aggregate_kpi": AggregateArgs,
             "compare_periods": AggregateArgs, "compare_daily_rates": AggregateArgs,
             "rank_table": RankArgs, "finish": FinishArgs}
TOOL_SCHEMAS = {name: cls.model_json_schema() for name, cls in ARGUMENTS.items()}


class Runtime:
    def __init__(self, snapshot, df):
        self.snapshot = snapshot
        self.df = df
        self.scope = FrozenScope.model_validate(snapshot["frozen_scope"])
        self.views = {}

    def execute(self, action):
        name = action.tool
        args = ARGUMENTS[name].model_validate(action.arguments)
        source_hash = self.snapshot["identity"]["dataset_hash"]
        if name == "finish":
            return {"finish_reason": args.reason}
        if name == "filter_scope":
            updated = self.scope.model_copy(deep=True)
            if args.period:
                p = self.scope.analysis_period
                if args.period.start < p.start or args.period.end > p.end:
                    raise HTTPException(422, detail={"code": "SCOPE_EXPANSION"})
                updated.analysis_period = args.period
            for key in ("country", "product"):
                requested = getattr(args, key)
                current = getattr(self.scope.filters, key)
                if requested is not None:
                    if current is not None and requested != current:
                        raise HTTPException(422, detail={"code": "SCOPE_EXPANSION"})
                    setattr(updated.filters, key, requested)
            self.scope = updated
            # Prior tables cannot be ranked after a scope change.
            self.views = {}
            return {"scope": self.scope.model_dump(mode="json"), "state_hash": digest(self.scope.model_dump(mode="json"))}
        if name == "aggregate_kpi":
            view = make_view(self.df, self.scope, Preparation(kpi_ids=args.kpi_ids, group_by=args.group_by), source_hash=source_hash)
        elif name == "compare_periods":
            if args.group_by != "none":
                raise HTTPException(422, detail={"code": "COMPARISON_GROUPING_UNSUPPORTED"})
            view = comparison_view(self.df, self.scope, args.kpi_ids, source_hash)
        elif name == "compare_daily_rates":
            if args.group_by != "none" or not requests_daily_rates(self.snapshot["generation_scenario"]):
                raise HTTPException(422, detail={"code": "DAILY_RATES_NOT_AUTHORIZED"})
            view = daily_comparison_view(self.df, self.scope, args.kpi_ids, source_hash)
        else:
            if args.table_ref not in self.views:
                raise HTTPException(422, detail={"code": "UNKNOWN_TABLE_REF"})
            source = self.views[args.table_ref]
            if source["group_by"] in ("comparison", "daily_comparison", "none") or args.kpi_id not in source["kpi_ids"]:
                raise HTTPException(422, detail={"code": "INVALID_RANKING_COLUMN"})
            view = deepcopy(source)
            ordered = sorted(source["rows"], key=lambda r: ((-r[args.kpi_id] if args.descending else r[args.kpi_id]), str(r["group"])))
            view["rows"] = [dict(r, rank=1 + sum((x[args.kpi_id] > r[args.kpi_id] if args.descending else x[args.kpi_id] < r[args.kpi_id]) for x in ordered)) for r in ordered[:args.top_k]]
            view["ranking"] = {"kpi_id": args.kpi_id, "top_k": args.top_k, "descending": args.descending,
                               "tie_policy": "competition ranks; group ascending for deterministic top-k cutoff",
                               "input_ref": args.table_ref, "total_groups": len(ordered)}
            view["provenance"] = dict(view["provenance"], operation="rank_table", input_ref=args.table_ref,
                                      result_hash=digest(view["rows"]))
            view["view_ref"] = "view_" + digest([source["view_ref"], action.model_dump(), view["rows"]])[:16]
        self.views[view["view_ref"]] = view
        return view
