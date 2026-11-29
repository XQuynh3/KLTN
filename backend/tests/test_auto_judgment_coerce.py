"""Offline tests for Auto judgment schema coercion and prompt compaction."""
import json

from app.v2.auto_evaluation import (
    _coerce_judgment_object,
    _compact_claim_for_judgment,
    _prepare_judgment_prompt,
    _validate_response,
)


def test_coerce_demotes_complete_when_unresolved_issues_present():
    coerced = _coerce_judgment_object({
        "ef_assessments": {},
        "judgment_status": "complete",
        "segmentation_complete": True,
        "unresolved_issues": ["caveat note"],
    }, set())
    assert coerced["judgment_status"] == "incomplete"
    assert "judgment_status_demoted_due_to_unresolved_issues" in coerced["unresolved_issues"]


def test_coerce_unwraps_ef_id_placeholder_and_promotes_top_level_facts():
    raw = {
        "ef_assessments": {
            "EF_ID": {
                "D01-EF01": {
                    "grade": 3,
                    "status": "complete",
                    "claim_ids": ["AC001"],
                    "supporting_spans": [{"start": 0, "end": 12, "text": "United Kingdom"}],
                    "reason": "match",
                    "evidence_refs": ["VIEW01"],
                    "omission_confirmed": False,
                    "unresolved_issues": [],
                }
            },
            "D01-EF02": {
                "grade": 0,
                "status": "complete",
                "claim_ids": [],
                "supporting_spans": [],
                "reason": "omitted",
                "evidence_refs": [],
                "omission_confirmed": True,
                "unresolved_issues": [],
            },
        },
        "D01-EF03": {
            "grade": 1,
            "status": "complete",
            "claim_ids": [],
            "supporting_spans": [],
            "reason": "partial",
            "evidence_refs": [],
            "omission_confirmed": False,
            "unresolved_issues": [],
        },
    }
    coerced = _coerce_judgment_object(raw, {"D01-EF01", "D01-EF02", "D01-EF03"})
    assert set(coerced["ef_assessments"]) == {"D01-EF01", "D01-EF02", "D01-EF03"}
    assert coerced["judgment_status"] == "incomplete"
    assert coerced["segmentation_complete"] is False


def test_validate_accepts_coerced_small_model_judgment():
    summary = "United Kingdom led sales."
    claims = [{
        "claim_id": "AC001",
        "quote": "United Kingdom led sales.",
        "span": {"resolved": {"start": 0, "end": len(summary)}},
        "status": "NEEDS_REVIEW",
        "extraction": {"quote": summary, "start": 0, "end": len(summary), "entity": ["United Kingdom"], "citations": []},
        "evidence": [],
        "citation_check": {"citations": [], "status": "NO_CITATION_PROVIDED"},
    }]
    reference = {
        "protocol_version": "P04-graded-v2",
        "reference_version": "fixture-v1",
        "citation_policy": "none",
        "expected_facts": [{
            "fact_id": "D01-EF01",
            "statement": "UK is top",
            "weight": 1,
            "weight_reason": "fixture",
            "anchors": {"0": "absent", "1": "limited", "2": "mostly", "3": "complete"},
            "evidence_refs": ["VIEW01"],
            "allowed_grades": [0, 1, 2, 3],
        }],
        "required_qualifications": [],
    }
    payload = {"trusted_evidence_inventory": ["VIEW01"], "attached_citations_by_claim": {"AC001": []}}
    malformed = {
        "ef_assessments": {
            "EF_ID": {
                "D01-EF01": {
                    "grade": 3,
                    "status": "complete",
                    "claim_ids": ["AC001"],
                    "supporting_spans": [{"start": 0, "end": 14, "text": "United Kingdom"}],
                    "reason": "country match",
                    "evidence_refs": ["VIEW01"],
                    "omission_confirmed": False,
                    "unresolved_issues": [],
                }
            }
        }
    }
    judgment = _validate_response(json.dumps(malformed), payload, summary, claims, reference,
                                  {"generation_input": {}, "operation_history": []})
    assert "D01-EF01" in judgment["ef_assessments"]
    assert judgment["judgment_status"] == "incomplete"
    assert judgment["segmentation_complete"] is False


def test_prepare_judgment_prompt_preserves_anchors_and_claim_evidence():
    fat_claim = {
        "claim_id": "AC001",
        "quote": "United Kingdom led.",
        "status": "SUPPORTED",
        "reason": "exact match",
        "span": {
            "model_reported": {"start": 0, "end": 10},
            "resolved": {"start": 0, "end": 19},
            "resolution_method": "unique_exact_quote",
            "status": "ANCHORED",
            "occurrences": [{"start": 0, "end": 19}],
        },
        "extraction_validation": {"status": "ANCHORED", "version": "v1", "diagnostics": ["x" * 200]},
        "extraction": {"quote": "United Kingdom led.", "start": 0, "end": 19, "entity": ["United Kingdom"], "number": 1},
        "evidence": [{
            "table_ref": "VIEW01",
            "status": "SUPPORTED",
            "reference_row": {"value": 1, "entity": "United Kingdom", "raw_row": {"noise": True}},
            "debug": {"skip": True},
        }],
        "field_diagnostics": [{"field": "rank", "status": "UNRESOLVED"}],
    }
    anchors = {
        "0": "Required assertion omitted or contradicted with no usable correct answer.",
        "1": "UNUSED: this single assertion has no partial unit.",
        "2": "UNUSED: unresolved or conflicting assertions require review under the binary anchor.",
        "3": "Clearly and correctly states this assertion in its required context.",
    }
    payload = {
        "summary": "United Kingdom led.",
        "expected_facts": [{
            "fact_id": "D01-EF01",
            "statement": "UK top",
            "weight": 1,
            "allowed_grades": [0, 1, 2, 3],
            "evidence_refs": ["VIEW01"],
            "anchors": anchors,
            "weight_reason": "long " * 40,
        }, {
            "fact_id": "D01-EF02",
            "statement": "NL second",
            "weight": 1,
            "allowed_grades": [0, 3],
            "evidence_refs": ["VIEW01"],
            "anchors": {
                "0": "Netherlands assertion missing.",
                "3": "Netherlands assertion stated correctly.",
            },
        }],
        "extracted_and_verified_claims": [fat_claim],
        "trusted_evidence_inventory": ["VIEW01"],
    }
    prompt = _prepare_judgment_prompt(payload)
    assert "field_diagnostics" not in prompt
    assert "extraction_validation" not in prompt
    assert "weight_reason" not in prompt
    assert '"noise"' not in prompt
    assert "D01-EF01" in prompt
    assert anchors["0"] in prompt
    assert anchors["3"] in prompt
    assert "Netherlands assertion stated correctly." in prompt
    assert prompt.count('"anchors"') == 2
    assert "United Kingdom" in prompt
    assert '"table_ref":"VIEW01"' in prompt or '"table_ref": "VIEW01"' in prompt
    assert '"value":1' in prompt or '"value": 1' in prompt
    compacted = _compact_claim_for_judgment(fat_claim)
    assert compacted["claim_id"] == "AC001"
    assert compacted["evidence"][0]["table_ref"] == "VIEW01"
    assert compacted["evidence"][0]["reference_row"]["value"] == 1
    assert "raw_row" not in compacted["evidence"][0]["reference_row"]
