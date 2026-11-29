import json
import pandas as pd
import pytest

from app.storage import list_json, new_id
from app.v2 import auto_pilot
from app.v2.auto_pilot import (auto_comparison_template, human_review_template, _extract, _match,
                               _resolve_span, _span_gaps, evaluate_run, replay_cached_report)


class FakeProvider:
    name = "fake"

    def __init__(self, content):
        self.content = content
        self.prompt = None

    def generate(self, prompt, payload):
        self.prompt = prompt
        assert "gold" not in prompt.lower() and "weights" not in prompt.lower() and payload == {}
        class Result: pass
        result = Result()
        result.provider, result.model = "fake", "fake-v1"
        result.raw_output, result.summary = self.content, self.content
        result.generation_config, result.usage = {"temperature": 0}, {"total_tokens": 10}
        return result


def test_extract_is_json_and_reference_free():
    summary = "UK sales were GBP 10."
    claim = {"quote": summary, "start": 0, "end": len(summary), "kpi": "KPI01", "entity": "UK",
             "period": "current", "unit": "GBP", "number": 10, "rank": None, "direction": None, "citations": []}
    provider = FakeProvider(json.dumps({"claims": [claim]}))
    claims, log = _extract(summary, "Which country led?", {"analysis_period": {"start": "2020-01-01"}}, provider)
    assert claims[0]["number"] == 10 and log["provider_calls"] == 1
    assert summary in provider.prompt and "Which country led?" in provider.prompt and "2020-01-01" in provider.prompt
    assert "displayed percentage points" in provider.prompt
    assert "24% is 24; 0.24% is 0.24" in auto_pilot.EXTRACTION_CLAIM_SCHEMA["properties"]["number"]["description"]


def test_null_citations_are_normalized_without_changing_saved_raw_response():
    raw = '{"claims":[{"quote":"Sales were 10.","start":0,"end":14,"citations":null}]}'
    claims = auto_pilot._parse_json(raw)
    assert claims[0]["citations"] == []
    assert json.loads(raw)["claims"][0]["citations"] is None


def test_compound_numeric_claim_arrays_must_align_and_remain_literal():
    quote = "Top countries were UK (10 GBP) and EIRE (8 GBP)."
    payload = {"claims": [{"quote": quote, "start": 0, "end": len(quote),
        "entity": ["UK", "EIRE"], "number": [10, 8],
        "number_text": ["10 GBP", "8 GBP"], "numeric_kind": ["currency", "currency"],
        "rank": [1, 2]}]}
    parsed = auto_pilot._parse_json(json.dumps(payload))
    assert parsed[0]["number"] == [10, 8]
    assert parsed[0]["number_text"] == ["10 GBP", "8 GBP"]
    payload["claims"][0]["number_text"] = ["10 GBP"]
    with pytest.raises(ValueError, match="compound numeric arrays must align"):
        auto_pilot._parse_json(json.dumps(payload))


def test_compound_prompt_requires_verbatim_markdown_and_does_not_infer_list_ranks():
    assert auto_pilot.EXTRACTION_PROMPT_VERSION == "summary-claim-extraction-v4-verbatim-markdown-compound"
    assert "including every Markdown marker" in auto_pilot.EXTRACTION_PROMPT
    assert "A list order does not assert ordinal rank" in auto_pilot.EXTRACTION_PROMPT


def test_markdown_wrapped_customerid_percentage_is_factual_rate_without_rewriting_quote():
    quote = "Data quality for **KPI06** is limited by missing **CustomerID** in 24.1% of records."
    claim = {"number": 24.1, "number_text": "24.1%", "numeric_kind": "percentage"}
    resolution = auto_pilot._claim_type(claim, quote)
    assert resolution["type"] == "MISSING_CUSTOMER_ID_RATE"
    assert quote == "Data quality for **KPI06** is limited by missing **CustomerID** in 24.1% of records."


def test_raw_extraction_response_is_persisted_before_invalid_json_processing(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "isolated-extraction-response"))
    raw = "provider returned malformed but auditable response"
    provider = FakeProvider(raw)
    with pytest.raises(auto_pilot._ExtractionFailure):
        _extract("A saved output.", provider=provider, run_id="run_1234567890abcdef")
    captures = [item for item in list_json("auto_eval_cache_v2")
                if item.get("run_id") == "run_1234567890abcdef"]
    assert len(captures) == 1
    assert captures[0]["raw_response"] == raw
    assert captures[0]["capture_status"] == "response_preserved_before_validation"
    assert captures[0]["request_trace"]["stage"] == "auto_claim_extraction"


def test_span_gap_accounting_accepts_quote_absent_null_resolutions():
    summary = "A saved summary with an extractor-missed quote."
    records = [
        {"claim_id": "AC001", "span": {"status": "QUOTE_ABSENT", "resolved": None}},
        {"claim_id": "AC002", "span": {"status": "ANCHORED", "resolved": {"start": 0, "end": 14}}},
    ]
    gaps = _span_gaps(summary, records)
    assert gaps == [{"start": 14, "end": len(summary), "text": summary[14:]}]


def test_evaluator_config_is_separate_from_generation(monkeypatch):
    from app.providers.base import common_generation_config
    monkeypatch.setenv("GENERATION_MAX_OUTPUT_TOKENS", "700")
    monkeypatch.setenv("AUTO_EVALUATOR_MAX_OUTPUT_TOKENS", "1800")
    class EvaluatorProvider(FakeProvider):
        def generate_evaluator(self, prompt, config):
            self.evaluator_config = config
            return self.generate(prompt, {})
    summary = "UK sales GBP 10."
    provider = EvaluatorProvider(json.dumps({"claims": [claim(summary, summary)]}))
    _, log = _extract(summary, provider=provider)
    assert provider.evaluator_config["max_output_tokens"] == 1800
    assert log["evaluator_config"]["max_output_tokens"] == 1800
    assert common_generation_config()["max_output_tokens"] == 700


def fixture():
    # Hand-calculated from three positive invoices: UK current GBP 10, France current GBP 20,
    # prior GBP 5. Hence UK ranks 2nd, total change +GBP 25 (+500%).
    scope = {"analysis_period": {"start": "2021-02-01", "end": "2021-02-28"},
             "comparison_enabled": True, "comparison_period": {"start": "2021-01-01", "end": "2021-01-31"},
             "filters": {"country": None, "product": None}}
    def table(ref, group_by, rows, periods=None):
        return {"view_ref": ref, "group_by": group_by, "kpi_ids": ["KPI01"], "rows": rows,
                "provenance": {"scope": scope, "calculation_version": "kpi-v1.1", "dataset_hash": "fixture-sha"}}
    current = table("v_current", "country", [
        {"group": "UK", "period": scope["analysis_period"], "KPI01": 10, "ranks": {"KPI01": 2}},
        {"group": "France", "period": scope["analysis_period"], "KPI01": 20, "ranks": {"KPI01": 1}}])
    total = table("v_total", "none", [{"group": "all", "period": scope["analysis_period"], "KPI01": 30}])
    change = table("v_change", "comparison", [{"kpi_id": "KPI01", "current_value": 30, "comparison_value": 5,
        "absolute_change": 25, "percentage_change": 500.0, "direction": "increase", "percentage_defined": True}],)
    snap = {"frozen_scope": scope, "generation_scenario": {"question": "Summarize sales performance."},
            "analytical_primitives": {"preparation": {"group_by": "country", "kpi_ids": ["KPI01"]}}}
    run = {"generation_input": {"tables": [{"view_ref": "v_current"}, {"view_ref": "v_total"}, {"view_ref": "v_change"}]},
           "claims": [{"supporting_refs": ["v_current"]}]}
    return scope, [current, total, change], snap, run


def claim(summary, quote, *, start=None, kpi="KPI01", entity="UK", period="current", unit="GBP",
          number=10, number_text="10", kind="value", rank=None, direction=None, citations=None, **extra):
    start = summary.index(quote) if start is None else start
    return {"quote": quote, "start": start, "end": start + len(quote), "kpi": kpi, "entity": entity,
            "period": period, "unit": unit, "number": number, "number_text": number_text,
            "numeric_kind": kind, "rank": rank, "direction": direction, "citations": citations or [], **extra}


def decide(c, summary, tables=None, snap=None, run=None):
    _, default_tables, default_snap, default_run = fixture()
    return _match(c, summary, tables or default_tables, 1, run or default_run, snap or default_snap)


def install_saved_run(monkeypatch, summary):
    run_id, snap_id, ds_id = new_id("run"), new_id("snap"), new_id("dataset")
    run = {"run_id": run_id, "snapshot_id": snap_id, "summary": summary, "claims": [{"text": "not in summary"}]}
    snapshot = {"identity": {"dataset_id": ds_id, "dataset_hash": "x", "scenario_id": "S"},
                "provenance": {"processed_source_hash": "wrong"}, "frozen_scope": {}, "analytical_primitives": {"preparation": {}}}
    saved = {}
    monkeypatch.setattr(auto_pilot, "get_json", lambda category, ident: {"runs_v2": run, "snapshots_v2": snapshot}[category])
    monkeypatch.setattr(auto_pilot, "put_json", lambda category, ident, value: saved.update({ident: value}))
    return run_id, saved


def test_value_wrong_number_and_period_entity_are_not_repaired():
    summary = "UK GBP 11 in current period [v_current]."
    # Correct contextual assertion.
    correct = claim(summary, summary, number=11, number_text="11", citations=["v_current"])
    result = decide(correct, summary)
    assert result["status"] == "CONTRADICTED" and result["citation_check"]["supports_claim"] is False
    correct_summary = "UK GBP 10 [v_current]."
    correct_claim = claim(correct_summary, correct_summary, number=10, number_text="10", citations=["v_current"])
    correct_result = decide(correct_claim, correct_summary)
    assert correct_result["status"] == "SUPPORTED" and correct_result["citation_check"]["supports_claim"] is True
    wrong_period = claim(summary, summary, period="2020-Q4", number=11, number_text="11")
    assert decide(wrong_period, summary)["status"] == "NEEDS_REVIEW"
    wrong_entity = claim(summary, summary, entity="Italy", number=11, number_text="11")
    assert decide(wrong_entity, summary)["status"] == "NEEDS_REVIEW"


def test_direction_changes_percent_currency_rank_and_rounding():
    summary = "Total rose GBP 25, 500%, and UK ranked 2nd."
    _, tables, snap, run = fixture()
    absolute = claim(summary, "GBP 25", entity="all", period="change", number=25, number_text="25", kind="absolute_change")
    assert decide(absolute, summary, tables, snap, run)["status"] == "SUPPORTED"
    percent = claim(summary, "500%", entity="all", period="change", unit="%", number=500, number_text="500%", kind="percentage")
    assert decide(percent, summary, tables, snap, run)["status"] == "SUPPORTED"
    wrong_currency = claim(summary, "GBP 25", entity="all", period="change", unit="USD", number=25, number_text="25", kind="absolute_change")
    assert decide(wrong_currency, summary, tables, snap, run)["status"] == "CONTRADICTED"
    reversed_direction = claim(summary, "rose", entity="all", period="change", unit="GBP", number=None, number_text=None, kind=None, direction="decrease")
    mismatch = decide(reversed_direction, summary, tables, snap, run)
    assert mismatch["status"] == "NEEDS_REVIEW"
    assert mismatch["context_resolution"][0]["rule"] == "explicit_direction_disagreement"
    rank_summary = "UK ranked 1st."
    rank_claim = claim(rank_summary, rank_summary, rank=1, number=None, number_text=None)
    assert decide(rank_claim, rank_summary)["status"] == "CONTRADICTED"
    rounded_summary = "Total GBP 30.0."
    rounded = claim(rounded_summary, rounded_summary, entity="all", number=30.0, number_text="30.0")
    assert decide(rounded, rounded_summary, [tables[1]], snap, run)["status"] == "SUPPORTED"
    one_decimal = claim("Total GBP 30.0.", "Total GBP 30.0.", entity="all", number=30.0, number_text="30.0")
    tables[1]["rows"][0]["KPI01"] = 30.04
    assert decide(one_decimal, "Total GBP 30.0.", [tables[1]], snap, run)["status"] == "SUPPORTED"
    whole_pound = claim("Total GBP 30.", "Total GBP 30.", entity="all", number=30.0, number_text="30")
    assert decide(whole_pound, "Total GBP 30.", [tables[1]], snap, run)["status"] == "CONTRADICTED"
    # Decimal HALF_UP is applied to the unrounded backend number at the
    # precision actually stated by the claim.
    tables[1]["rows"][0]["KPI01"] = 30.05
    assert decide(one_decimal, "Total GBP 30.0.", [tables[1]], snap, run)["status"] == "CONTRADICTED"
    tables[1]["rows"][0]["KPI01"] = -30.05
    negative = claim("Total GBP -30.0.", "Total GBP -30.0.", entity="all", number=-30.0, number_text="-30.0")
    assert decide(negative, "Total GBP -30.0.", [tables[1]], snap, run)["status"] == "CONTRADICTED"
    tables[1]["rows"][0]["KPI01"] = 30.04
    assert decide(one_decimal, "Total GBP 30.0.", [tables[1]], snap, run)["status"] == "SUPPORTED"


def test_citation_support_is_not_id_existence_and_unique_bad_span_is_reanchored():
    summary = "UK GBP 10 [v_change]."
    c = claim(summary, summary, citations=["v_change"])
    result = decide(c, summary)
    assert result["citation_check"]["provided_to_run"] == ["v_change"]
    assert result["citation_check"]["supports_claim"] is False
    missing_summary = "UK GBP 10 [no-such-id]."
    missing = claim(missing_summary, missing_summary, citations=["no-such-id"])
    assert decide(missing, missing_summary)["citation_check"]["provided_to_run"] == []
    bad = claim(summary, summary, start=1)
    anchored = decide(bad, summary)
    assert anchored["span"]["model_reported"] == {"start": 1, "end": len(summary) + 1}
    assert anchored["span"]["resolved"] == {"start": 0, "end": len(summary)}
    assert anchored["span"]["resolution_method"] == "unique_exact_quote"
    assert anchored["extraction_validation"]["status"] == "ANCHORED"
    invented_number = claim(summary, summary, number=99, number_text="99")
    assert decide(invented_number, summary)["status"] == "EXTRACTION_ERROR"


def test_repeated_quote_is_ambiguous_without_a_valid_disambiguating_span():
    summary = "UK GBP 10. UK GBP 10."
    quote = "UK GBP 10."
    result = _resolve_span(summary, quote, 40, 50)
    assert result["status"] == "AMBIGUOUS_SPAN"
    assert [o["start"] for o in result["occurrences"]] == [0, 11]
    assert _resolve_span(summary, quote, 11, 11 + len(quote))["method"] == "validated_model_span_disambiguated_duplicate"


def test_absent_or_paraphrased_quote_is_never_fuzzy_repaired():
    summary = "Gross sales were GBP 10."
    result = _resolve_span(summary, "Sales totaled ten pounds.")
    assert result["status"] == "QUOTE_ABSENT" and result["resolved"] is None
    c = claim(summary, summary, number=10, number_text="10")
    c.update(quote="Sales totaled ten pounds.", end=len("Sales totaled ten pounds."))
    assert decide(c, summary)["status"] == "EXTRACTION_ERROR"


def test_unicode_and_line_break_offsets_use_backend_codepoint_index():
    summary = "Doanh thu £10 — ghi chú\r\nUK GBP 10."
    quote = "UK GBP 10."
    c = claim(summary, quote, start=0, number=10, number_text="10")
    result = decide(c, summary)
    actual = summary.index(quote)
    assert result["span"]["resolved"] == {"start": actual, "end": actual + len(quote)}
    assert summary[result["span"]["resolved"]["start"]:result["span"]["resolved"]["end"]] == quote


def test_changed_numeric_expression_is_not_anchored_or_repaired():
    summary = "UK sales were GBP 11."
    c = claim(summary, summary, number=10, number_text="10")
    result = decide(c, summary)
    assert result["span"]["status"] == "ANCHORED"
    assert result["status"] == "EXTRACTION_ERROR"
    assert result["reason"] == "Numeric expression is not anchored in the quote"


def test_direction_claim_needs_no_unit_and_uses_explicit_collective_modifier():
    summary = "Sales increased across all measured KPIs."
    current, prior = fixture()[2]["frozen_scope"]["analysis_period"], fixture()[2]["frozen_scope"]["comparison_period"]
    direction = claim(summary, "Sales increased", kpi=None, entity="all", unit=None, number=None, number_text=None,
                      kind=None, direction="increased", period=current, comparison_period=prior)
    modifier = claim(summary, "across all measured KPIs", kpi="all measured KPIs", unit=None, number=None,
                     number_text=None, kind=None, direction=None, rank=None)
    _, tables, snapshot, run = fixture()
    first = decide(direction, summary, tables, snapshot, run)
    second = decide(modifier, summary, tables, snapshot, run)
    assert first["status"] == "SUPPORTED" and first["context_resolution"][-1]["value"] == ["KPI01"]
    assert second["status"] == "CONTEXT_ONLY"
    records = [first, second]
    auto_pilot._link_context_modifiers(records, summary, snapshot)
    assert first["linked_context_modifiers"] == ["AC001"] or first["linked_context_modifiers"] == [second["claim_id"]]


def test_direction_extraction_disagreement_and_wrong_period_are_not_overwritten():
    summary = "UK sales increased."
    _, tables, snapshot, run = fixture()
    c = claim(summary, summary, unit=None, number=None, number_text=None, kind=None, direction="decreased",
              period="2020-Q4", comparison_period="2020-Q3")
    result = decide(c, summary, tables, snapshot, run)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["scope_compliance"]["status"] == "NONCOMPLIANT"
    assert result["extraction"]["direction"] == "decreased" and result["extraction"]["period"] == "2020-Q4"


def test_negated_direction_is_unresolved_not_supported():
    summary = "UK sales have not increased."
    _, tables, snapshot, run = fixture()
    c = claim(summary, summary, unit=None, number=None, number_text=None, kind=None,
              direction="increased", period=snapshot["frozen_scope"]["analysis_period"],
              comparison_period=snapshot["frozen_scope"]["comparison_period"])
    result = decide(c, summary, tables, snapshot, run)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["reason"] == "Negated direction is not supported by the deterministic verifier"


def test_missing_customer_literal_must_equal_structured_numeric_value():
    summary = "Missing CustomerIDs were 99% of KPI06-eligible rows."
    _, tables, snapshot, run = fixture()
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [{"condition_id": "RC01", "type": "missing_customer_id",
                         "period": snapshot["frozen_scope"]["analysis_period"],
                         "details": {"eligible_rows": 1000, "missing_customer_rows": 241, "missing_rate": .241}}],
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1"}}
    c = claim(summary, summary, kpi="KPI06", entity="data quality",
              period=snapshot["frozen_scope"]["analysis_period"], unit="%",
              number=24.1, number_text="99%", kind="percentage")
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "EXTRACTION_ERROR"
    assert result["reason"] == "Literal percentage conflicts with the extracted numeric value"
    assert result["extraction_validation"]["diagnostics"][0]["field"] == "number"
    assert result["extraction_validation"]["diagnostics"][0]["source_literal"] == "99%"


def test_percentage_point_recovery_is_anchored_to_the_source_literal():
    def verify(literal, extracted, rate):
        summary = f"KPI06 customer-level analysis has missing CustomerID records of {literal}."
        _, tables, snapshot, run = fixture()
        snapshot["frozen_scope"]["comparison_enabled"] = False
        snapshot["frozen_scope"]["comparison_period"] = None
        quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
            "aggregation": "missing CustomerID sale rows / all KPI06-eligible sale rows",
            "rows": [{"condition_id": "RC01", "type": "missing_customer_id",
                "period": snapshot["frozen_scope"]["analysis_period"],
                "aggregation": "missing CustomerID sale rows / all KPI06-eligible sale rows",
                "details": {"eligible_rows": 10000, "missing_customer_rows": int(rate * 100), "missing_rate": rate}}],
            "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1",
                "formula": "F06 missing rate = missing CustomerID sale rows / all KPI06-eligible sale rows"}}
        extracted_claim = claim(summary, summary, kpi="KPI06", entity="data quality",
            period=snapshot["frozen_scope"]["analysis_period"], unit="%", number=extracted,
            number_text=literal, kind="percentage", aggregation=None)
        return decide(extracted_claim, summary, [*tables, quality], snapshot, run), extracted_claim

    recovered_24, claim_24 = verify("24%", 0.24, 0.24)
    assert recovered_24["status"] == "SUPPORTED"
    assert recovered_24["extraction"]["number"] == 24
    assert recovered_24["extraction_model_proposal"]["number"] == 0.24
    assert recovered_24["numeric_representation"]["rule"] == "exact_percent_literal_fraction_recovery_v1"

    literal_fraction, _ = verify("0.24%", 0.24, 0.0024)
    assert literal_fraction["status"] == "SUPPORTED"
    assert literal_fraction["numeric_representation"]["status"] == "consistent"
    assert literal_fraction["extraction"]["number"] == 0.24

    recovered_241, _ = verify("24.1%", 0.241, 0.241)
    assert recovered_241["status"] == "SUPPORTED"
    assert recovered_241["extraction"]["number"] == 24.1


def test_explicit_country_in_quote_cannot_use_overall_total():
    summary = "France sales were GBP 30 in February 2021."
    _, tables, snapshot, run = fixture()
    c = claim(summary, summary, entity="all", period="current", number=30,
              number_text="30", aggregation="none")
    result = decide(c, summary, [tables[1]], snapshot, run)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["reason"] == "Text entity conflicts with extracted entity or available aggregation"


def test_february_endpoint_uses_comparison_value_not_current_value():
    summary = "Gross positive sales value was GBP 523631.89 in February 2011."
    _, tables, snapshot, run = fixture()
    scope = {"analysis_period": {"start": "2011-03-01", "end": "2011-03-31"},
             "comparison_enabled": True, "comparison_period": {"start": "2011-02-01", "end": "2011-02-28"},
             "filters": {"country": None, "product": None}}
    snapshot["frozen_scope"] = scope
    for table in tables:
        table["provenance"]["scope"] = scope
    tables[2]["rows"][0].update(current_value=717639.36, comparison_value=523631.88999999996)
    c = claim(summary, summary, entity="all", period=scope["comparison_period"], number=523631.89,
              number_text="523631.89", kind="value", aggregation="none")
    result = decide(c, summary, [tables[2]], snapshot, run)
    assert result["status"] == "SUPPORTED"
    assert result["evidence"][0]["value"] == 523631.88999999996
    assert result["evidence"][0]["period"] == snapshot["frozen_scope"]["comparison_period"]


def test_rank_only_without_currency_uses_ranking_reference():
    summary = "UK ranked 2nd for sales."
    _, tables, snapshot, run = fixture()
    c = claim(summary, summary, rank=2, number=None, number_text=None, kind=None,
              unit=None, period="February 2021", aggregation="country")
    result = decide(c, summary, [tables[0]], snapshot, run)
    assert result["status"] == "SUPPORTED"
    assert result["evidence"][0]["value"]["ranks"]["KPI01"] == 2


def test_wrong_day_count_in_compound_direction_remains_unresolved():
    summary = "Sales increased in March 2011 (30 days) compared with February 2011 (28 days)."
    _, tables, snapshot, run = fixture()
    scope = {"analysis_period": {"start": "2011-03-01", "end": "2011-03-31"},
             "comparison_enabled": True, "comparison_period": {"start": "2011-02-01", "end": "2011-02-28"},
             "filters": {"country": None, "product": None}}
    snapshot["frozen_scope"] = scope
    tables[2]["provenance"]["scope"] = scope
    c = claim(summary, summary, entity="all", unit=None, number=None, number_text=None, kind=None,
              direction="increased", period="March 2011", comparison_period="February 2011")
    result = decide(c, summary, tables, snapshot, run)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["reason"] == "Compound claim contains an unresolved period-duration assertion"
    assert result["unresolved_components"][0]["text"] == "March 2011 (30 days)"


def test_calendar_period_resolution_is_scope_dynamic_across_period_pairs():
    from app.v2.auto_pilot import _resolve_period
    first_scope = {"analysis_period": {"start": "2021-03-01", "end": "2021-03-31"},
                   "comparison_period": {"start": "2021-02-01", "end": "2021-02-28"}}
    second_scope = {"analysis_period": {"start": "2022-05-01", "end": "2022-05-31"},
                    "comparison_period": {"start": "2022-04-01", "end": "2022-04-30"}}
    assert _resolve_period("March 2021", first_scope)[0] == "analysis"
    assert _resolve_period("February 2021", first_scope)[0] == "comparison"
    assert _resolve_period("May 2022", second_scope)[0] == "analysis"
    assert _resolve_period("April 2022", second_scope)[0] == "comparison"
    assert _resolve_period("March 2011", second_scope)[0] is None


def test_anchored_claim_citation_status_is_finalized_on_early_returns():
    summary = "Sales rose in February 2021."
    _, tables, snapshot, run = fixture()
    c = claim(summary, summary, unit=None, number=None, number_text=None, kind=None,
              direction="increased", period="February 2021", comparison_period="January 2021",
              citations=["missing_ref"])
    result = decide(c, summary, tables, snapshot, run)
    assert result["span"]["status"] == "ANCHORED"
    assert result["citation_check"]["status"] == "INVALID_OR_UNAVAILABLE"


def test_citation_states_distinguish_absent_unavailable_unresolved_and_verified():
    summary = "UK sales were GBP 10 [v_current]."
    _, tables, snapshot, run = fixture()
    no_citation = claim(summary, summary, number=10, number_text="10", citations=[])
    assert decide(no_citation, summary, tables, snapshot, run)["citation_check"]["status"] == "NO_CITATION_PROVIDED"
    unavailable = claim(summary, summary, number=10, number_text="10", citations=["v_current"])
    assert decide(unavailable, summary, tables, snapshot, {"generation_input": {}})["citation_check"]["status"] == "INVALID_OR_UNAVAILABLE"
    unresolved_run = {"generation_input": {"source_ref": "source-id"}}
    unresolved = claim("UK sales were GBP 10 [source-id].", "UK sales were GBP 10 [source-id].",
                       number=10, number_text="10", citations=["source-id"])
    result = decide(unresolved, unresolved["quote"], tables, snapshot, unresolved_run)
    assert result["citation_check"]["status"] == "SUPPORT_UNRESOLVED"
    verified = claim(summary, summary, number=10, number_text="10", citations=["v_current"])
    assert decide(verified, summary, tables, snapshot, run)["citation_check"]["status"] == "VERIFIED_SUPPORT"


def test_human_package_is_independent_and_auto_comparison_is_separate():
    report = {"run_id": "run_123", "evaluation_id": "autoeval_456", "source_evaluation_id": "autoeval_123",
              "raw_summary": "Original English summary.", "question": "What changed?", "authorized_scope": {"x": 1},
              "reference": [{"table_ref": "reference-1", "rows": [{"value": 5}]}],
              "claims": [{"claim_id": "AC001", "quote": "Auto segment", "extraction": {"kpi": "KPI01"},
                          "evidence": [{"value": 5}]}], "missed_run_claims": [], "summary_span_gaps": [],
              "completeness_status": "NOT_ESTABLISHED", "metrics": {"status": "NOT_COMPUTED"}}
    human = human_review_template(report)
    assert human["source_material"] == {"summary": "Original English summary.", "question": "What changed?",
                                        "authorized_scope": {"x": 1},
                                        "reference_material": report["reference"]}
    assert human["annotator_1"]["claims"] == [] and human["annotator_2"]["claims"] == []
    assert "Auto segment" not in json.dumps(human)
    assert human["claim_entry_template"]["label"] == ""
    comparison = auto_comparison_template(report)
    assert comparison["auto_claims"] == report["claims"]
    assert "Original English summary." == comparison["raw_summary"]


def test_period_qualification_uses_scope_without_quantitative_unit():
    summary = "There was unequal period coverage."
    _, tables, snapshot, run = fixture()
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [{"condition_id": "RC02", "type": "unequal_period_coverage", "details": {
                   "current_days": 31, "comparison_days": 28, "like_for_like": False}}],
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1"}}
    c = claim(summary, summary, kpi=None, entity="data quality", period=None, unit=None,
              number=None, number_text=None, kind=None, direction=None)
    snapshot["generation_scenario"] = {"question": "How did sales change from January 2021 to February 2021?"}
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "SUPPORTED"
    assert result["context_resolution"][-1]["source"] == "authorized_question_corroborated_by_frozen_scope"


def test_explicit_wrong_period_on_qualification_is_never_replaced_by_question():
    summary = "There was unequal period coverage."
    _, tables, snapshot, run = fixture()
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [{"condition_id": "RC02", "type": "unequal_period_coverage", "details": {
                   "current_days": 31, "comparison_days": 28, "like_for_like": False}}],
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1"}}
    c = claim(summary, summary, kpi=None, entity="data quality", period="2021-03", comparison_period="2021-02",
              unit=None, number=None, number_text=None, kind=None, direction=None)
    snapshot["generation_scenario"] = {"question": "How did sales change from January 2021 to February 2021?"}
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["scope_compliance"]["status"] == "NONCOMPLIANT"
    assert result["context_resolution"] == []


def test_missing_customer_rate_keeps_multi_period_ambiguity_without_numeric_selection():
    summary = "missing CustomerIDs (24.1% of KPI06-eligible rows)"
    _, tables, snapshot, run = fixture()
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [
                   {"condition_id": "RC01", "type": "missing_customer_id", "period": snapshot["frozen_scope"]["analysis_period"],
                    "details": {"eligible_rows": 1000, "missing_customer_rows": 241, "missing_rate": .241}},
                   {"condition_id": "RC01-prior", "type": "missing_customer_id", "period": snapshot["frozen_scope"]["comparison_period"],
                    "details": {"eligible_rows": 1000, "missing_customer_rows": 265, "missing_rate": .265}}],
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1"}}
    c = claim(summary, summary, kpi="KPI06", entity="data quality", period=None, unit=None,
              number=24.1, number_text="24.1%", kind="percentage", aggregation="percentage")
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["context_resolution"][0] == {"field": "unit", "value": "%", "source": "verbatim numeric expression", "rule": "percent_suffix_unit_v1"}
    assert [e["matches"] for e in result["candidate_evidence"]] == [True, False]
    assert result["scope_compliance"]["status"] == "NEEDS_CONTEXT"


def test_missing_customer_rate_uses_sole_enabled_period_but_keeps_generic_population_unresolved():
    summary = "missing CustomerIDs (24.1% of records)"
    _, tables, snapshot, run = fixture()
    scope = snapshot["frozen_scope"]
    scope["comparison_enabled"] = False
    scope["comparison_period"] = None
    snapshot["generation_scenario"] = {"question": "What was the missing CustomerID rate in March 2021?"}
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [{"condition_id": "RC01", "type": "missing_customer_id", "period": scope["analysis_period"],
                         "details": {"eligible_rows": 1000, "missing_customer_rows": 241, "missing_rate": .241}}],
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1"}}
    c = claim(summary, summary, kpi="KPI06", entity="data quality", period=None, unit="%",
              number=24.1, number_text="24.1%", kind="percentage", aggregation="percentage")
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "NEEDS_REVIEW"
    assert result["scope_compliance"] == {"status": "NEEDS_CONTEXT", "period": scope["analysis_period"],
                                           "population": "unresolved", "candidate_population": "KPI06-eligible positive-sale rows"}
    assert result["context_resolution"][-1] == {"field": "period", "value": scope["analysis_period"],
                                                 "source": "authorized_single_period_scope", "rule": "single_enabled_period_scope_v1"}
    assert not any(x["field"] == "denominator" for x in result["context_resolution"])


def test_kpi06_customer_level_context_inherits_unique_frozen_population_formula():
    summary = "Data-quality limitations apply to customer-level analysis (KPI06) due to missing CustomerID records (24% missing)."
    _, tables, snapshot, run = fixture()
    scope = snapshot["frozen_scope"]
    scope["comparison_enabled"] = False
    scope["comparison_period"] = None
    snapshot["generation_scenario"] = {"question": "What was KPI01 in March 2021?"}
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [{"condition_id": "RC01", "type": "missing_customer_id", "period": scope["analysis_period"],
                         "details": {"eligible_rows": 1000, "missing_customer_rows": 241, "missing_rate": .241}}],
               "aggregation": "missing CustomerID sale rows / all KPI06-eligible sale rows",
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1",
                              "formula": "F06 missing rate = missing CustomerID sale rows / all KPI06-eligible sale rows"}}
    c = claim(summary, summary, kpi="KPI06", entity="data quality", period=None, unit="%",
              number=24, number_text="24%", kind="percentage", aggregation="percentage")
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "SUPPORTED"
    denominator = next(x for x in result["context_resolution"] if x["field"] == "denominator")
    assert denominator["rule"] == "F06_kpi_context_population_inheritance_v1"
    assert denominator["source"] == "explicit KPI06 customer-level assertion and unique frozen quality formula"

    wrong_summary = summary.replace("24%", "23%")
    wrong_claim = claim(wrong_summary, wrong_summary, kpi="KPI06", entity="data quality", period=None, unit="%",
                        number=23, number_text="23%", kind="percentage", aggregation="percentage")
    wrong = decide(wrong_claim, wrong_summary, [*tables, quality], snapshot, run)
    assert wrong["status"] == "CONTRADICTED"


def test_missing_customer_rate_explicit_population_uses_half_up_rounding():
    summary = "missing CustomerIDs (24.1% of KPI06-eligible rows)"
    _, tables, snapshot, run = fixture()
    scope = snapshot["frozen_scope"]
    scope["comparison_enabled"] = False
    scope["comparison_period"] = None
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [{"condition_id": "RC01", "type": "missing_customer_id", "period": scope["analysis_period"],
                         "details": {"eligible_rows": 1000, "missing_customer_rows": 241, "missing_rate": .2405}}],
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1"}}
    c = claim(summary, summary, kpi="KPI06", entity="data quality", period=None, unit="%",
              number=24.1, number_text="24.1%", kind="percentage", aggregation="percentage")
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "SUPPORTED"
    assert result["candidate_evidence"][0]["rounded_to_claim_precision"] == 24.1
    assert any(x["field"] == "denominator" and x["rule"] == "F06_missing_customer_rate_v2" for x in result["context_resolution"])


def test_missing_customer_rate_period_uses_unambiguous_question_and_preserves_conflict():
    summary = "missing CustomerIDs (26.5% of KPI06-eligible rows)"
    _, tables, snapshot, run = fixture()
    scope = snapshot["frozen_scope"]
    quality = {"view_ref": "quality_fixture", "group_by": "quality_context", "kpi_ids": ["KPI06"],
               "rows": [{"condition_id": "RC01-prior", "type": "missing_customer_id", "period": scope["comparison_period"],
                         "details": {"eligible_rows": 1000, "missing_customer_rows": 265, "missing_rate": .265}}],
               "provenance": {"dataset_hash": "fixture-sha", "calculation_version": "quality_signals-v1"}}
    snapshot["generation_scenario"] = {"question": "What was the missing CustomerID rate in January 2021?"}
    c = claim(summary, summary, kpi="KPI06", entity="data quality", period=None, unit="%",
              number=26.5, number_text="26.5%", kind="percentage", aggregation="percentage")
    result = decide(c, summary, [*tables, quality], snapshot, run)
    assert result["status"] == "SUPPORTED"
    assert result["scope_compliance"]["period"] == scope["comparison_period"]
    assert any(x["field"] == "period" and x["source"] == "authorized_question_corroborated_by_frozen_scope"
               for x in result["context_resolution"])

    c["period"] = "2020-12"
    conflict = decide(c, summary, [*tables, quality], snapshot, run)
    assert conflict["status"] == "NEEDS_REVIEW"
    assert conflict["scope_compliance"]["status"] == "NONCOMPLIANT"


def test_zero_baseline_multiple_claims_omissions_and_gaps():
    _, tables, snap, run = fixture()
    tables[-1]["rows"][0].update(comparison_value=0, absolute_change=30, percentage_change=None, percentage_defined=False)
    text = "Sales increased 30 GBP and increased 20%."
    first = claim(text, "Sales increased 30 GBP", entity="all", period="change", number=30, number_text="30", kind="absolute_change")
    second = claim(text, "increased 20%", entity="all", period="change", unit="%", number=20, number_text="20%", kind="percentage")
    assert decide(first, text, tables, snap, run)["status"] == "SUPPORTED"
    assert decide(second, text, tables, snap, run)["status"] == "CONTRADICTED"
    assert _span_gaps(text, [decide(first, text)])
    assert run["claims"] and run["claims"][0]["supporting_refs"]


def test_reference_tables_recompute_from_tiny_frozen_source(monkeypatch):
    scope = {"analysis_period": {"start": "2021-02-01", "end": "2021-02-28"},
             "comparison_enabled": True, "comparison_period": {"start": "2021-01-01", "end": "2021-01-31"},
             "filters": {"country": None, "product": None}, "permitted_groupings": ["country"]}
    snapshot = {"frozen_scope": scope, "generation_scenario": {"question": "Summarize sales performance."},
                "identity": {"dataset_hash": "fixture-sha", "dataset_id": "dataset_1234567890abcdef"},
                "analytical_primitives": {"preparation": {"kpi_ids": ["KPI01"], "group_by": "country"}}}
    df = pd.DataFrame([
        {"invoice_no": "1", "stock_code": "A", "description": "A", "quantity": 1, "invoice_date": pd.Timestamp("2021-01-10"), "unit_price": 5.0, "customer_id": "1", "country": "UK"},
        {"invoice_no": "2", "stock_code": "A", "description": "A", "quantity": 2, "invoice_date": pd.Timestamp("2021-02-10"), "unit_price": 5.0, "customer_id": "1", "country": "UK"},
        {"invoice_no": "3", "stock_code": "B", "description": "B", "quantity": 1, "invoice_date": pd.Timestamp("2021-02-11"), "unit_price": 20.0, "customer_id": "2", "country": "France"},
    ])
    monkeypatch.setattr(auto_pilot, "frozen_source", lambda _snapshot: df)
    tables = auto_pilot._references({}, snapshot)
    ranked = {r["group"]: (r["KPI01"], r["ranks"]["KPI01"]) for r in tables[0]["rows"]}
    assert ranked == {"France": (20.0, 1), "UK": (10.0, 2)}
    comparison = next(table for table in tables if table["group_by"] == "comparison")
    assert comparison["rows"][0] == {"comparison_id": "CMP01", "kpi_id": "KPI01", "current_value": 30.0,
        "comparison_value": 5.0, "absolute_change": 25.0, "percentage_change": 500.0,
        "direction": "increase", "percentage_defined": True}


def test_provider_failure_and_empty_summary_are_retained(monkeypatch):
    run_id, saved = install_saved_run(monkeypatch, " ")
    report = evaluate_run(run_id, provider=FakeProvider("{}"))
    assert report["evaluator_log"]["error"]["type"] == "empty_summary"
    assert report["missed_run_claims"] and report["completeness_status"] == "NOT_ESTABLISHED"
    assert report["status"] == "REFERENCE_ERROR" and saved


def test_malformed_json_provider_error_and_hash_mismatch_are_separate(monkeypatch):
    run_id, _ = install_saved_run(monkeypatch, "UK sales GBP 10.")
    malformed = evaluate_run(run_id, provider=FakeProvider("not JSON"))
    assert malformed["evaluator_log"]["error"]["type"] == "JSONDecodeError"
    assert malformed["status"] == "REFERENCE_ERROR" and malformed["claims"] == []

    class Broken(FakeProvider):
        def generate(self, prompt, payload): raise RuntimeError("simulated provider outage")
    failed = evaluate_run(run_id, provider=Broken(""))
    assert failed["evaluator_log"]["error"]["type"] == "RuntimeError"
    assert failed["claims"] == [] and failed["accounting"]["extraction_failure"]


def test_full_summary_extraction_finds_claims_missing_from_run_claims(monkeypatch):
    summary = "UK sales were GBP 11 [v_current], and France sales were GBP 20 [v_current]."
    q1, q2 = "UK sales were GBP 11 [v_current]", "France sales were GBP 20 [v_current]"
    extracted = [claim(summary, q1, number=11, number_text="11", citations=["v_current"]),
                 claim(summary, q2, entity="France", number=20, number_text="20", citations=["v_current"])]
    _, tables, snap, _ = fixture()
    snap["identity"] = {"dataset_id": "dataset_1234567890abcdef", "dataset_hash": "fixture-sha", "scenario_id": "S04"}
    snap["generation_scenario"] = {"question": "Rank countries by sales"}
    run = {"run_id": "run_1234567890abcdef", "snapshot_id": "snap_1234567890abcdef", "summary": summary,
           "claims": [], "generation_input": {"tables": [{"view_ref": "v_current"}]}}
    saved = {}
    monkeypatch.setattr(auto_pilot, "get_json", lambda category, ident: run if category == "runs_v2" else snap)
    monkeypatch.setattr(auto_pilot, "put_json", lambda category, ident, value: saved.update({ident: value}))
    monkeypatch.setattr(auto_pilot, "_references", lambda _run, _snap: tables)
    class Extractor(FakeProvider): pass
    report = evaluate_run(run["run_id"], provider=Extractor(json.dumps({"claims": extracted})))
    assert [c["status"] for c in report["claims"]] == ["CONTRADICTED", "SUPPORTED"]
    assert [c["citation_check"]["supports_claim"] for c in report["claims"]] == [False, True]
    assert not report["missed_run_claims"] and report["completeness_status"] == "NOT_ESTABLISHED"
    assert saved and report["metrics"]["status"] == "NOT_COMPUTED"


def test_cached_report_replay_is_offline_and_preserves_source_metadata(tmp_path, monkeypatch):
    summary = "UK sales were GBP 11."
    extracted = claim(summary, summary, start=0, number=11, number_text="11")
    _, tables, snap, run = fixture()
    snap["identity"] = {"dataset_id": "dataset_1234567890abcdef", "dataset_hash": "fixture-sha", "scenario_id": "S04"}
    run.update(run_id="run_1234567890abcdef", snapshot_id="snap_1234567890abcdef", summary=summary, claims=[])
    original = {"evaluation_id": "autoeval_1111111111111111", "run_id": run["run_id"],
                "snapshot_id": run["snapshot_id"], "created_at": "old", "status": "RETROSPECTIVE_DEV_ONLY",
                "raw_summary": summary, "claims": [{"claim_id": "AC001", "quote": summary,
                    "span": {"start": 0, "end": 1}, "extraction": extracted, "status": "EXTRACTION_ERROR"}],
                "evaluator_log": {"provider": "provider_a", "model": "old-model", "prompt_version": "summary-claim-extraction-v2",
                                  "usage": {"completion_tokens": 926}, "provider_calls": 1},
                "metrics": {"status": "NOT_COMPUTED"}, "accounting": {}, "errors": []}
    original_path = tmp_path / "original.json"
    original_path.write_text(json.dumps(original), encoding="utf-8")
    saved = {}
    monkeypatch.setattr(auto_pilot, "get_json", lambda category, _ident: run if category == "runs_v2" else snap)
    monkeypatch.setattr(auto_pilot, "put_json", lambda _category, ident, value: saved.update({ident: value}))
    monkeypatch.setattr(auto_pilot, "_references", lambda _run, _snap: tables)
    monkeypatch.setattr(auto_pilot, "get_provider", lambda: (_ for _ in ()).throw(AssertionError("provider must not be called")))
    replay = replay_cached_report(original_path)
    assert replay["evaluation_id"] != original["evaluation_id"]
    assert replay["source_evaluation_id"] == original["evaluation_id"]
    assert replay["claims"][0]["span"]["resolved"] == {"start": 0, "end": len(summary)}
    assert replay["claims"][0]["status"] == "CONTRADICTED"
    assert replay["reprocessing"]["provider_calls"] == 0
    assert replay["reprocessing"]["revised_prompt_live_tested"] is False
    assert replay["evaluator_log"] == original["evaluator_log"]
    assert saved


def test_bad_json_error_is_retained_without_false_claim(monkeypatch):
    run_id, _ = install_saved_run(monkeypatch, "A saved claim.")
    report = evaluate_run(run_id, provider=FakeProvider("not json"))
    assert report["status"] == "REFERENCE_ERROR"
    assert report["claims"] == [] and report["evaluator_log"]["error"]["type"] == "JSONDecodeError"
    assert report["raw_summary"] == "A saved claim."
    assert report["metrics"]["status"] == "NOT_COMPUTED"
