from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class Period(BaseModel):
    start: date
    end: date

    @model_validator(mode="after")
    def check_range(self):
        if self.end < self.start:
            raise ValueError("period.end must be >= period.start")
        return self


class Filters(BaseModel):
    country: str | None = None
    product: str | None = None


class Scope(BaseModel):
    analysis_period: Period
    comparison_enabled: bool = False
    comparison_period: Period | None = None
    filters: Filters = Field(default_factory=Filters)

    @model_validator(mode="after")
    def check_compare(self):
        if self.comparison_enabled and self.comparison_period is None:
            raise ValueError("comparison_period is required when comparison_enabled=true")
        if not self.comparison_enabled and self.comparison_period is not None:
            raise ValueError("comparison_period requires comparison_enabled=true")
        return self


class ScenarioDefinition(BaseModel):
    scenario_id: str
    target_refs: list[str] = Field(default_factory=list)


class AnalyticsRequest(BaseModel):
    dataset_id: str = Field(examples=["dataset_001"])
    scope: Scope
    scenario: ScenarioDefinition | None = None


class KPI(BaseModel):
    id: Literal["KPI01", "KPI02", "KPI03", "KPI04", "KPI05", "KPI06"]
    name: str
    value: float | int
    unit: str
    formula_id: Literal["F01", "F02", "F03", "F04", "F05", "F06"]


class Comparison(BaseModel):
    comparison_id: str
    kpi_id: str
    current_value: float | int
    comparison_value: float | int
    absolute_change: float | int
    percentage_change: float | None
    direction: Literal["increase", "decrease", "unchanged"]
    percentage_defined: bool


class DerivedPattern(BaseModel):
    pattern_id: str
    type: Literal[
        "conflicting_signal",
        "consistent_growth",
        "consistent_decline",
        "cancellation_pressure",
        "volume_value_divergence",
    ]
    statement: str
    supporting_refs: list[str]


class ReportingCondition(BaseModel):
    condition_id: str
    type: Literal[
        "zero_baseline",
        "missing_customer_id",
        "partial_period",
        "unequal_period_coverage",
        "sparse_evidence",
        "non_c_negative_adjustment",
    ]
    severity: Literal["info", "warning"] = "warning"
    applies_to: list[str] = Field(default_factory=list)
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class DerivedContext(BaseModel):
    context_id: str
    source_condition_ref: str
    type: str
    text: str
    verified: Literal[True] = True


class UserProvidedContext(BaseModel):
    context_id: str
    text: str
    verified: Literal[False] = False


class ContextBundle(BaseModel):
    derived: list[DerivedContext] = Field(default_factory=list)
    user_provided: UserProvidedContext | None = None


class Evidence(BaseModel):
    evidence_id: str
    type: Literal["kpi", "comparison", "derived_pattern"]
    supports_refs: list[str]
    source_refs: list[str]
    display_value: str | None = None
    description: str


class ExpectedFact(BaseModel):
    fact_id: str
    fact_type: Literal["kpi", "comparison", "derived_pattern"]
    statement: str
    supporting_refs: list[str]
    importance: Literal["high", "medium", "low"] = "high"


class RequiredQualification(BaseModel):
    qualification_id: str
    trigger_condition_ref: str
    requirement_type: str
    requirement: str
    expected_interpretation: str


class ForbiddenClaimType(BaseModel):
    type: Literal[
        "causal_explanation",
        "future_prediction",
        "profitability_claim",
        "customer_motivation",
        "scope_generalization",
    ]
    description: str


class EvaluationReference(BaseModel):
    expected_facts: list[ExpectedFact] = Field(default_factory=list)
    required_qualifications: list[RequiredQualification] = Field(default_factory=list)
    forbidden_claim_types: list[ForbiddenClaimType] = Field(default_factory=list)


class AnalyticalResults(BaseModel):
    kpis: list[KPI] = Field(default_factory=list)
    comparisons: list[Comparison] = Field(default_factory=list)
    derived_patterns: list[DerivedPattern] = Field(default_factory=list)


class Interpretation(BaseModel):
    reporting_conditions: list[ReportingCondition] = Field(default_factory=list)
    context: ContextBundle = Field(default_factory=ContextBundle)


class Grounding(BaseModel):
    evidence: list[Evidence] = Field(default_factory=list)


class Provenance(BaseModel):
    dataset_hash: str | None = None
    preprocessing_version: str = "v1"
    kpi_dictionary_version: str = "v1.1"
    rulebook_version: str = "v1"
    scenario_id: str | None = None
    created_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AnalyticalSnapshot(BaseModel):
    snapshot_id: str
    dataset_id: str
    schema_version: Literal["1.0"] = "1.0"
    scope: Scope
    analytical_results: AnalyticalResults
    interpretation: Interpretation
    grounding: Grounding
    evaluation_reference: EvaluationReference
    provenance: Provenance


class AnalyticsResponse(BaseModel):
    snapshot_id: str
    analytical_snapshot: AnalyticalSnapshot


class Method(str, Enum):
    B1 = "B1"
    B2 = "B2"
    B3 = "B3"
    M1 = "M1"


class SummaryScope(BaseModel):
    type: Literal["entire_analysis", "single_kpi"] = "entire_analysis"
    kpi_id: str | None = None

    @model_validator(mode="after")
    def check_kpi(self):
        valid = {f"KPI{i:02d}" for i in range(1, 7)}
        if self.type == "single_kpi" and self.kpi_id not in valid:
            raise ValueError("single_kpi needs kpi_id KPI01..KPI06")
        if self.type == "entire_analysis" and self.kpi_id is not None:
            raise ValueError("entire_analysis requires kpi_id=null")
        return self


class SummaryRequest(BaseModel):
    snapshot_id: str
    method: Method
    summary_scope: SummaryScope = Field(default_factory=SummaryScope)
    user_context: str | None = None


class GenerationClaim(BaseModel):
    text: str
    supporting_refs: list[str] = Field(default_factory=list)


class SummaryResponse(BaseModel):
    run_id: str
    snapshot_id: str
    method: Method
    summary: str
    claims: list[GenerationClaim]
    provider: str
    model: str
    prompt_version: str


class SummaryRun(BaseModel):
    run_id: str
    snapshot_id: str
    benchmark_run_id: str | None = None
    method: Method
    summary_scope: SummaryScope
    provider: str
    model: str
    generation_config: dict[str, Any]
    prompt_version: str
    prompt: str
    generation_input: dict[str, Any]
    raw_output: str
    summary: str
    claims: list[GenerationClaim]
    user_context: UserProvidedContext | None = None
    created_at: str


class BenchmarkRequest(BaseModel):
    snapshot_id: str


class AnnotationTarget(BaseModel):
    target_type: Literal["expected_fact", "required_qualification", "claim", "traceability"]
    target_id: str
    label: str = Field(min_length=1)
    note: str | None = None


class AnnotationRequest(BaseModel):
    benchmark_run_id: str
    method: Method
    annotations: list[AnnotationTarget] = Field(min_length=1)
