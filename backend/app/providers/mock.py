"""Deterministic mock provider used only for plumbing and tests."""

from __future__ import annotations

import json
from typing import Any

from .base import ProviderResult, common_generation_config


class MockProvider:
    name = "mock"

    def generate(
        self,
        prompt: str,
        payload: dict[str, Any],
    ) -> ProviderResult:
        del prompt

        comparisons = payload.get("comparisons", [])
        claims: list[dict[str, Any]] = []

        for comp in comparisons[:2]:
            if comp["percentage_defined"]:
                text = (
                    f'{comp["kpi_id"]} '
                    f'{comp["direction"]}d by '
                    f'{abs(comp["percentage_change"]):.2f}% '
                    "compared with the comparison period."
                )
            else:
                text = (
                    f'{comp["kpi_id"]} has an undefined '
                    "percentage change because the "
                    "comparison baseline is zero."
                )

            claims.append(
                {
                    "text": text,
                    "supporting_refs": [
                        comp["comparison_id"]
                    ],
                }
            )

        if not claims and payload.get("kpis"):
            kpi = payload["kpis"][0]
            text = (
                f'{kpi["name"]} was '
                f'{kpi["value"]:,.2f} '
                f'{kpi["unit"]}.'
            )
            claims.append(
                {
                    "text": text,
                    "supporting_refs": [kpi["id"]],
                }
            )

        if (
            "derived_patterns" in payload
            and payload["derived_patterns"]
        ):
            pattern = payload["derived_patterns"][0]
            claims.append(
                {
                    "text": pattern["statement"],
                    "supporting_refs": [
                        pattern["pattern_id"]
                    ],
                }
            )

        if (
            "derived_context" in payload
            and payload["derived_context"]
        ):
            context = payload["derived_context"][0]
            claims.append(
                {
                    "text": context["text"],
                    "supporting_refs": [
                        context["source_condition_ref"]
                    ],
                }
            )

        summary = " ".join(
            claim["text"] for claim in claims
        )

        raw_output = json.dumps(
            {
                "summary": summary,
                "claims": claims,
            },
            ensure_ascii=False,
        )

        return ProviderResult(
            provider="mock",
            model="mock-deterministic",
            summary=summary,
            claims=claims,
            raw_output=raw_output,
            generation_config=common_generation_config(),
        )
