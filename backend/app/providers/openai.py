"""OpenAI provider retained for backward compatibility."""

from __future__ import annotations

import json
import os
from typing import Any

from fastapi import HTTPException

from ..schemas import GenerationClaim
from .base import ProviderResult, build_request_audit, complete_request_audit, common_generation_config


class OpenAIProvider:
    name = "openai"

    def generate(
        self,
        prompt: str,
        payload: dict[str, Any],
    ) -> ProviderResult:
        del payload

        api_key = os.getenv("OPENAI_API_KEY")

        if not api_key:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "LLM_NOT_CONFIGURED",
                    "message": (
                        "Set OPENAI_API_KEY or use "
                        "GENERATION_MODE=mock for smoke tests."
                    ),
                },
            )

        model = os.getenv(
            "OPENAI_MODEL",
            "gpt-4.1-mini",
        )

        config = common_generation_config()
        request_body = {"model": model, "temperature": config["temperature"],
                        "max_tokens": config["max_output_tokens"], "messages": [{"role": "user", "content": prompt}],
                        "response_format": {"type": "json_object"}}
        request_audit = build_request_audit(self.name, model, request_body)

        try:
            from openai import OpenAI

            client = OpenAI(
                api_key=api_key,
                timeout=45.0,
                max_retries=0,
            )

            response = client.chat.completions.create(
                **request_body,
            )

            raw_output = (
                response.choices[0]
                .message.content
                or ""
            )

            parsed = json.loads(raw_output)

            summary = str(
                parsed.get("summary", "")
            )

            claims = parsed.get("claims", [])

            if not summary:
                raise ValueError(
                    "Model returned an empty summary"
                )

            if not isinstance(claims, list):
                raise ValueError(
                    "claims must be a list"
                )

            for claim in claims:
                GenerationClaim.model_validate(
                    claim
                )

            return ProviderResult(
                provider="openai",
                model=model,
                summary=summary,
                claims=claims,
                raw_output=raw_output,
                generation_config=config,
                usage=response.usage.model_dump() if response.usage else None,
                request_audit=complete_request_audit(request_audit, response_id=getattr(response, "id", None),
                    raw_response={"content": raw_output}, parsed_response=parsed,
                    finish_reason=getattr(response.choices[0], "finish_reason", None),
                    usage=response.usage.model_dump() if response.usage else None),
            )

        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "LLM_REQUEST_FAILED",
                    "message": str(exc),
                },
            ) from exc
