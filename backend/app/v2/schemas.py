from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, computed_field, model_validator
from ..schemas import Period as LegacyPeriod, Scope


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Period(LegacyPeriod):
    model_config = ConfigDict(extra="forbid")


QuestionType = Literal["overview", "trend", "comparison", "ranking", "mixed_signal", "data_quality"]
KpiId = Literal["KPI01", "KPI02", "KPI03", "KPI04", "KPI05", "KPI06"]
Grouping = Literal["none", "month", "country", "product"]
Method = Literal["B1", "B2", "B3"]


class Filters(Strict):
    country: str | None = None
    product: str | None = None


class FrozenScope(Strict):
    analysis_period: Period
    comparison_enabled: bool = False
    comparison_period: Period | None = None
    filters: Filters = Field(default_factory=Filters)
    permitted_groupings: list[Grouping] = Field(default_factory=lambda: ["none", "month", "country", "product"], min_length=1)

    @model_validator(mode="after")
    def comparison_valid(self):
        if self.comparison_enabled != (self.comparison_period is not None):
            raise ValueError("comparison_enabled must match comparison_period presence")
        return self

    def legacy(self):
        return Scope.model_validate(self.model_dump(exclude={"permitted_groupings"}))


class Preparation(Strict):
    version: Literal["views-v2.0"] = "views-v2.0"
    kpi_ids: list[KpiId] = Field(default_factory=lambda: ["KPI01"], min_length=1, max_length=6)
    group_by: Grouping = "none"

    @model_validator(mode="after")
    def unique_kpis(self):
        if len(self.kpi_ids) != len(set(self.kpi_ids)):
            raise ValueError("kpi_ids must be unique")
        return self


class GenerationScenario(Strict):
    scenario_id: str = Field(min_length=1, max_length=100)
    question_id: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=4000)
    question_type: QuestionType
    role_goal: str = Field(min_length=1, max_length=1000)
    scope: FrozenScope
    preparation: Preparation = Field(default_factory=Preparation)


class AnalyticsRequest(Strict):
    dataset_id: str
    generation_scenario: GenerationScenario


class PrepareExperimentRequest(Strict):
    dataset_id: str
    scenario_id: str
    catalogue_hash: str
    evaluation_mode: bool = False


class CatalogueScenario(Strict):
    scenario_id: str
    question_id: str
    question: str
    question_type: QuestionType
    role_goal: str
    scope: FrozenScope | None
    preparation: Preparation | None
    preparable: bool
    scope_locked: bool
    unavailable_reason: str | None = None


class CatalogueResponse(Strict):
    catalogue_version: str
    catalogue_hash: str
    scenarios: list[CatalogueScenario]


class GenerationConfig(Strict):
    version: Literal["generation-v2.0"] = "generation-v2.0"
    top_n: int = Field(default=8, ge=1, le=50)
    max_steps: int = Field(default=8, ge=1, le=20)
    no_progress_limit: int = Field(default=2, ge=1, le=3)


class SummaryRequest(Strict):
    snapshot_id: str
    method: Method
    config: GenerationConfig = Field(default_factory=GenerationConfig)


class BenchmarkRequest(Strict):
    snapshot_id: str
    config: GenerationConfig = Field(default_factory=GenerationConfig)


class ExpectedFact(Strict):
    fact_id: str
    statement: str
    weight: float = Field(gt=0)
    evidence_refs: list[str] = Field(min_length=1)


class RequiredQualification(Strict):
    qualification_id: str
    requirement: str
    evidence_refs: list[str] = Field(default_factory=list)


class EvaluationReference(Strict):
    scenario_id: str
    snapshot_id: str
    expected_facts: list[ExpectedFact] = Field(min_length=1)
    gold_numerical_values: dict[str, float | str | None] = Field(default_factory=dict)
    required_qualifications: list[RequiredQualification] = Field(default_factory=list)
    unsupported_claim_types: list[str] = Field(default_factory=list)
    annotation_metadata: dict[str, str] = Field(default_factory=dict)
    split: Literal["DEV", "HELD-OUT"] = "DEV"
    freeze_status: Literal["PENDING", "FROZEN"] = "PENDING"
    final_score_inclusion: bool = False
    protocol_version: str = "pilot-v1"
    generation_config: GenerationConfig = Field(default_factory=GenerationConfig)

    @model_validator(mode="after")
    def unique_ids(self):
        for items, key in [(self.expected_facts, "fact_id"), (self.required_qualifications, "qualification_id")]:
            ids = [getattr(x, key) for x in items]
            if len(ids) != len(set(ids)):
                raise ValueError("Duplicate reference IDs")
        if self.final_score_inclusion and (self.split != "HELD-OUT" or self.freeze_status != "FROZEN"):
            raise ValueError("Final score inclusion requires FROZEN HELD-OUT")
        return self


class ClaimAnnotation(Strict):
    claim_id: str
    text: str = Field(min_length=1)
    label: Literal["Supported", "Contradicted", "Unsupported", "Not evaluable"]
    evidence_refs: list[str] = Field(default_factory=list)
    numerical_correct: bool | None = None
    numerical_error_type: str | None = None
    scope_error: bool = False
    notes: str | None = None


class Annotation(Strict):
    run_id: str
    annotator_id: str = Field(min_length=1)
    claims: list[ClaimAnnotation]
    expected_fact_coverage: dict[str, bool]
    required_qualification_coverage: dict[str, bool]
    question_relevance: int = Field(ge=1, le=4)
    scope_fidelity: bool
    segmentation_complete: Literal[True]


class P04ExpectedFact(Strict):
    fact_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    weight: StrictInt | StrictFloat
    weight_reason: str = Field(min_length=1)
    anchors: dict[str, str]
    evidence_refs: list[str] = Field(default_factory=list)
    # Optional for backward compatibility: absent means all P04 grades 0-3.
    allowed_grades: list[StrictInt] | None = None
    numeric_policy: dict[str, Any] | None = None

    @model_validator(mode="after")
    def valid_reference_weight_and_anchors(self):
        import math
        if isinstance(self.weight, bool) or not math.isfinite(float(self.weight)) or self.weight <= 0:
            raise ValueError("weight must be positive and finite")
        if set(self.anchors) != {"0", "1", "2", "3"} or any(not v.strip() for v in self.anchors.values()):
            raise ValueError("anchors must define non-empty grades 0, 1, 2 and 3")
        if self.allowed_grades is not None:
            if (not self.allowed_grades or len(set(self.allowed_grades)) != len(self.allowed_grades) or
                    any(g not in (0, 1, 2, 3) for g in self.allowed_grades)):
                raise ValueError("allowed_grades must be unique grade integers from 0 to 3")
            for grade in set((0, 1, 2, 3)) - set(self.allowed_grades):
                if not any(marker in self.anchors[str(grade)].casefold() for marker in ("unused", "not used")):
                    raise ValueError(f"Disallowed grade {grade} must be explicitly marked unused")
        if self.numeric_policy is not None:
            policy = self.numeric_policy
            required = {"accepted_representations", "precision_rule", "allowed_grades",
                        "numeric_error_partial_credit_enabled", "threshold", "threshold_units",
                        "rationale", "boundary_examples"}
            if not required <= set(policy) or type(policy.get("numeric_error_partial_credit_enabled")) is not bool:
                raise ValueError("numeric_policy is missing required review fields")
            if policy["numeric_error_partial_credit_enabled"]:
                threshold = policy.get("threshold")
                if (isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or threshold <= 0 or
                        not isinstance(policy.get("threshold_units"), str) or not policy["threshold_units"].strip()):
                    raise ValueError("Enabled numeric partial credit requires a positive threshold and units")
        return self


class P04Qualification(Strict):
    qualification_id: str = Field(min_length=1)
    requirement: str = Field(min_length=1)
    applicable: bool
    trigger: str = ""
    reason: str = ""
    evidence_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def applicable_has_prepared_basis(self):
        if self.applicable and (not self.trigger.strip() or not self.reason.strip() or not self.evidence_refs):
            raise ValueError("Applicable QL requires trigger, reason and evidence_refs")
        return self


class P04Reference(Strict):
    protocol_version: Literal["P04-graded-v2"] = "P04-graded-v2"
    reference_version: str = Field(min_length=1)
    scenario_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    dataset_hash: str = Field(min_length=1)
    question_id: str = Field(min_length=1)
    citation_policy: Literal["none", "all_factual"]
    expected_facts: list[P04ExpectedFact]
    required_qualifications: list[P04Qualification] = Field(default_factory=list)
    reference_status: Literal["PENDING", "FROZEN", "NOT_APPLICABLE"] = "PENDING"
    split: Literal["DEV", "HELD-OUT"] = "DEV"
    provenance: dict[str, Any]

    @model_validator(mode="after")
    def unique_reference_ids(self):
        facts = [f.fact_id for f in self.expected_facts]
        qls = [q.qualification_id for q in self.required_qualifications]
        if len(facts) != len(set(facts)) or len(qls) != len(set(qls)):
            raise ValueError("Reference IDs must be unique")
        if not facts and self.reference_status != "NOT_APPLICABLE":
            raise ValueError("An empty EF set must be explicitly NOT_APPLICABLE")
        if facts and self.reference_status == "NOT_APPLICABLE":
            raise ValueError("A reference with EFs cannot be NOT_APPLICABLE")
        if self.split == "HELD-OUT" and self.reference_status != "FROZEN":
            raise ValueError("HELD-OUT references must be frozen")
        return self


class P04RetrospectiveDevAdoptionRequest(Strict):
    source_snapshot_id: str = Field(min_length=1)
    source_reference_version: str = Field(min_length=1)
    source_reference_hash: str = Field(min_length=1)
    adoption_reason: str = Field(min_length=12)


class P04EFAssessment(Strict):
    grade: StrictInt | None = None
    claim_ids: list[str] = Field(default_factory=list)
    reason: str = ""
    status: Literal["complete", "incomplete"]
    provenance: dict[str, Any]
    supporting_spans: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_issues: list[str] = Field(default_factory=list)
    notes: str = ""
    omission_confirmed: bool | None = None


class P04Annotation(Strict):
    protocol_version: Literal["P04-graded-v2"] = "P04-graded-v2"
    reference_version: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    annotator_id: str = Field(min_length=1)
    annotation_mode: Literal["strict", "final"]
    annotation_status: Literal["complete", "incomplete"]
    segmentation_complete: bool
    claim_processing_complete: bool
    claims: list[dict[str, Any]]
    repetition_notes: list[dict[str, Any]] = Field(default_factory=list)
    ef_assessments: dict[str, P04EFAssessment]
    qualification_assessments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    question_relevance: StrictInt | None = None
    clarity: StrictInt | None = None
    concision: dict[str, Any] | None = None
    style_preference: dict[str, Any] | None = None
    annotation_provenance: dict[str, Any] = Field(default_factory=dict)
    unresolved_issues: list[str] = Field(default_factory=list)
    source_summary: str | None = None
    workspace_contract_version: Literal["p04-human-review-workspace-v1"] | None = None
    revision_of_annotation_id: str | None = None
    revision_reason: str | None = None
    notes: dict[str, Any] = Field(default_factory=dict)
    excluded_claims: list[dict[str, Any]] = Field(default_factory=list)


class P04DraftRequest(Strict):
    contract_version: Literal["p04-human-review-workspace-v1"] = "p04-human-review-workspace-v1"
    run_id: str = Field(min_length=1)
    annotator_id: str = Field(min_length=1)
    snapshot_hash: str = Field(min_length=1)
    output_hash: str = Field(min_length=1)
    reference_version: str = Field(min_length=1)
    reference_hash: str = Field(min_length=1)
    revision_of_annotation_id: str | None = None
    annotation: dict[str, Any]
    completion_mode: Literal["independent", "assisted_after_auto"] = "independent"
    source_auto_evaluation_id: str | None = None
    reviewer_confirmed_auto_view: bool = False
    completion_reason: str | None = None


class P04HRR(Strict):
    run_id: str = Field(min_length=1)
    annotator_id: str = Field(min_length=1)
    rating: StrictInt
    source_output_hash: str = Field(min_length=1)
    independent_rating: Literal[True] = True

    @model_validator(mode="after")
    def hrr_range(self):
        if self.rating not in (1, 2, 3, 4, 5):
            raise ValueError("HRR must be an integer from 1 to 5")
        return self


class P04AutoEFProposal(Strict):
    suggested_grade: StrictInt | None = None
    claim_ids: list[str] = Field(default_factory=list)
    reason: str = ""
    status: Literal["proposed", "incomplete"]
    provenance: dict[str, Any]

    @model_validator(mode="after")
    def valid_proposal_grade(self):
        if self.suggested_grade is not None and self.suggested_grade not in (0, 1, 2, 3):
            raise ValueError("suggested_grade must be an integer from 0 to 3")
        return self


class P04AutoProposal(Strict):
    protocol_version: Literal["P04-graded-v2"] = "P04-graded-v2"
    run_id: str = Field(min_length=1)
    reference_version: str = Field(min_length=1)
    auto_evaluation_id: str = Field(min_length=1)
    evaluator_version: str = Field(min_length=1)
    ef_proposals: dict[str, P04AutoEFProposal] = Field(default_factory=dict)
    qualification_proposals: dict[str, dict[str, Any]] = Field(default_factory=dict)
    provenance: dict[str, Any]
    status: Literal["proposed", "incomplete"] = "proposed"


class ToolArgs(Strict):
    pass


class FilterArgs(Strict):
    period: Period | None = None
    country: str | None = None
    product: str | None = None


class AggregateArgs(Strict):
    kpi_ids: list[KpiId] = Field(min_length=1, max_length=6)
    group_by: Grouping = "none"

    @model_validator(mode="after")
    def unique_kpis(self):
        if len(self.kpi_ids) != len(set(self.kpi_ids)):
            raise ValueError("kpi_ids must be unique")
        return self


class RankArgs(Strict):
    table_ref: str
    kpi_id: KpiId
    top_k: int = Field(default=3, ge=1, le=100)
    descending: bool = True


class FinishArgs(Strict):
    reason: Literal["sufficient", "unsupported_question"] = "sufficient"


class Action(Strict):
    tool: Literal["filter_scope", "aggregate_kpi", "compare_periods", "compare_daily_rates", "rank_table", "finish"]
    arguments: dict


class Protocol(Strict):
    version: str = Field(min_length=1, max_length=100)
    freeze_status: Literal["PENDING", "FROZEN"] = "PENDING"
    scp_policy: Literal["supported_over_evaluable"] = "supported_over_evaluable"
    ucr_policy: Literal["unsupported_over_evaluable_excluding_contradicted"] = "unsupported_over_evaluable_excluding_contradicted"
    iwc_policy: Literal["binary_weighted_coverage"] = "binary_weighted_coverage"
    numerical_policy: Literal["human_correct_over_annotated_numerical_claims"] = "human_correct_over_annotated_numerical_claims"
    empty_denominator: Literal["null"] = "null"
    relevance_scale: Literal["1_to_4"] = "1_to_4"
    scope_policy: Literal["human_binary"] = "human_binary"
    segmentation_guidelines: str = Field(min_length=20)
    numerical_guidelines: str = Field(min_length=20)
    scope_guidelines: str = Field(min_length=20)
    reviewed_by: str = Field(min_length=1)


class Identity(Strict):
    snapshot_id: str
    dataset_id: str
    dataset_hash: str
    scenario_id: str
    question_id: str
    schema_version: Literal["2.0"]
    kpi_dictionary_version: str
    preprocessing_version: str


class BoundScenario(GenerationScenario):
    snapshot_id: str
    analytical_source_refs: list[str]


class AnalyticalView(Strict):
    view_ref: str
    group_by: str
    kpi_ids: list[KpiId]
    rows: list[dict[str, Any]]
    provenance: dict[str, Any]
    ranking: dict[str, Any] | None = None


class Snapshot(Strict):
    identity: Identity
    generation_scenario: BoundScenario
    frozen_scope: FrozenScope
    analytical_primitives: dict[str, Any]
    queryable_views: list[AnalyticalView]
    data_quality: list[dict[str, Any]]
    provenance: dict[str, Any]


class AnalyticsResponse(Strict):
    snapshot_id: str
    analytical_snapshot: Snapshot
    reference_readiness: dict[str, Any] = Field(default_factory=dict)


class Claim(Strict):
    text: str
    supporting_refs: list[str]
    start: int | None = None
    end: int | None = None


class RunResponse(Strict):
    run_id: str
    snapshot_id: str
    scenario_id: str
    question_id: str
    benchmark_run_id: str | None = None
    method: Method
    method_version: str
    prompt_version: str
    config: GenerationConfig
    source_snapshot_hash: str
    operation_history: list[dict[str, Any]]
    created_at: str
    is_mock: bool
    status: Literal["completed", "partial", "failed"]
    finish_reason: str
    provider_calls: int
    method_manifest: dict[str, Any]
    latency_ms: float
    generation_input: dict[str, Any] | None = None
    prompt: str | None = None
    summary: str | None = None
    claims: list[Claim] | None = None
    provider: str | None = None
    model: str | None = None
    raw_output: str | None = None
    generation_config: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    provider_usage_exceeds_requested_max: bool | None = None
    fact_generation_version: str | None = None
    candidate_facts: list[dict[str, Any]] | None = None
    selected_fact_ids: list[str] | None = None
    claim_refs_validated: bool | None = None
    factual_verification_performed: bool | None = None
    error_code: str | None = None
    error_diagnostics: dict[str, Any] | None = None
    final_request_trace: dict[str, Any] | None = None
    experiment_trace: dict[str, Any] | None = None
    answer_contract: dict[str, Any] | None = None
    claim_proposals: list[dict[str, Any]] | None = None
    claim_validation: dict[str, Any] | None = None

    @computed_field
    @property
    def candidate_fact_count(self) -> int:
        return len(self.candidate_facts or [])

    @computed_field
    @property
    def selected_facts(self) -> list[dict[str, Any]]:
        return (self.generation_input or {}).get("selected_facts", [])

    @computed_field
    @property
    def operation_count(self) -> int:
        return sum(s.get("status") == "success" and s.get("action", {}).get("tool") != "finish" for s in self.operation_history)

    @computed_field
    @property
    def planner_step_count(self) -> int:
        return len(self.operation_history)

    @computed_field
    @property
    def operation_trace(self) -> list[dict[str, Any]]:
        return [{k: step[k] for k in ("step", "action", "result", "status", "error_code", "diagnostics") if k in step} for step in self.operation_history]
