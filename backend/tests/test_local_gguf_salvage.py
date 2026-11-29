"""Offline tests for truncated local writer JSON salvage."""
from app.providers.local_gguf import _salvage_truncated_writer_json


def test_salvage_closes_truncated_summary_and_builds_claim():
    raw = (
        '{"summary": "\n**Top three countries by Gross Positive Sales Value (KPI01) in March 2011**:\n'
        '1. **United Kingdom**: GBP 586,230.28\n'
        '2. **Netherlands**: GBP 22,416.49\n'
        '3. **France**: GBP 14,589.55\n\n'
        '**Ranking details**:\n'
        '- United Kingdom leads with GBP 586,230.28.\n'
        '- Netherlands follows with GBP 22,416.49'
    )
    prompt = (
        'Return JSON. tables: [{"view_ref": "view_29ec7d17b038a498", "kpi_ids": ["KPI01"]}] '
        'data_quality: [{"condition_id": "RC01"}]'
    )
    salvaged = _salvage_truncated_writer_json(raw, prompt)
    assert salvaged is not None
    parsed, repaired = salvaged
    assert "United Kingdom" in parsed["summary"]
    assert parsed["claims"]
    assert parsed["claims"][0]["text"] in parsed["summary"]
    assert "view_29ec7d17b038a498" in parsed["claims"][0]["supporting_refs"]
    assert '"claims"' in repaired


def test_salvage_returns_none_without_evidence_ids():
    raw = '{"summary": "United Kingdom sales were GBP 1.00'
    assert _salvage_truncated_writer_json(raw, "no evidence identifiers here") is None
