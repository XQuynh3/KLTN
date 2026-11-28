"""Shared contract for all LLM generation providers."""

from __future__ import annotations

import os
import hashlib
import json
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ProviderResult:
    provider: str
    model: str
    summary: str
    claims: list[dict[str, Any]]
    raw_output: str
    generation_config: dict[str, Any]
    usage: dict[str, Any] | None = None
    finish_reason: str | None = None
    request_timing: dict[str, Any] | None = None
    request_audit: dict[str, Any] | None = None


def build_request_audit(provider: str, model: str, request_body: dict[str, Any], *,
                        context_limit: int | None = None) -> dict[str, Any]:
    """Capture the credential-free provider body at the adapter dispatch boundary."""
    serialized = json.dumps(request_body, ensure_ascii=False, separators=(",", ":"), default=str)
    return {
        "schema_version": "p04-provider-request-audit-v1",
        "provider": provider,
        "resolved_model": model,
        "request_body": request_body,
        "serialized_request": serialized,
        "serialized_request_utf8_bytes": len(serialized.encode("utf-8")),
        "request_content_sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        "limits": {
            "configured_model_context_limit": {"value": context_limit, "status": "reported" if context_limit else "unknown",
                                               "reason": None if context_limit else "Provider adapter does not expose a configured context limit."},
            "application_input_budget": {"value": None, "status": "unknown", "reason": "No separate application input-token budget is configured."},
            "output_cap": {"value": request_body.get("max_tokens", request_body.get("max_completion_tokens")),
                           "status": "configured" if request_body.get("max_tokens", request_body.get("max_completion_tokens")) is not None else "unknown"},
        },
        "response": {"status": "pending"},
    }


def complete_request_audit(audit: dict[str, Any] | None, *, response_id=None, raw_response=None,
                           parsed_response=None, finish_reason=None, usage=None, timing=None) -> dict[str, Any] | None:
    if audit is None:
        return None
    audit = dict(audit)
    audit["response"] = {"status": "received", "provider_response_id": response_id,
                         "raw_response": raw_response, "parsed_response": parsed_response,
                         "finish_reason": finish_reason, "usage": usage}
    audit["timing"] = timing
    return audit


class GenerationProvider(Protocol):
    name: str

    def generate(
        self,
        prompt: str,
        payload: dict[str, Any],
    ) -> ProviderResult:
        ...


def common_generation_config() -> dict[str, Any]:
    """
    Shared generation settings.

    GENERATION_* is the provider-neutral configuration.
    OPENAI_* remains as a backward-compatible fallback.
    """
    return {
        "temperature": float(
            os.getenv(
                "GENERATION_TEMPERATURE",
                os.getenv("OPENAI_TEMPERATURE", "0"),
            )
        ),
        "max_output_tokens": int(
            os.getenv(
                "GENERATION_MAX_OUTPUT_TOKENS",
                os.getenv(
                    "OPENAI_MAX_OUTPUT_TOKENS",
                    "700",
                ),
            )
        ),
    }
