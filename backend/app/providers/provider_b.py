"""Groq adapter; caller owns prompts, methods and evaluation."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from .base import ProviderResult, build_request_audit, complete_request_audit, common_generation_config
from ..schemas import GenerationClaim

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-20b"


def _error(status, code, message):
    return HTTPException(status_code=status, detail={"code": code, "message": message})


class ProviderB:
    name = "provider_b"

    def generate(self, prompt: str, payload: dict[str, Any]) -> ProviderResult:
        # Prompt already contains the projection. Never append or rewrite it.
        del payload
        key = os.getenv("GROQ_API_KEY", "").strip()
        if not key:
            raise _error(503, "LLM_NOT_CONFIGURED", "Set GROQ_API_KEY on the backend server.")
        model = os.getenv("PROVIDER_B_MODEL", DEFAULT_MODEL).strip()
        if not model:
            raise _error(503, "LLM_NOT_CONFIGURED", "PROVIDER_B_MODEL must not be empty.")
        config = common_generation_config()
        finish_reason = None
        stage = "response_parse"
        safe_usage = None
        response_model = model
        request_body = {"model": model, "messages": [{"role": "user", "content": prompt}],
                        "max_completion_tokens": config["max_output_tokens"], "response_format": {"type": "json_object"},
                        "temperature": config["temperature"]}
        request_audit = build_request_audit(self.name, model, request_body)
        request_started = time.perf_counter()
        request_started_at = datetime.now(timezone.utc).isoformat()
        try:
            with httpx.Client(timeout=45.0) as client:
                response = client.post(
                    GROQ_CHAT_COMPLETIONS_URL,
                    headers={"Authorization": f"Bearer {key}"},
                    json=request_body,
                )
                response.raise_for_status()
                body = response.json()
                usage = body.get("usage") if isinstance(body, dict) and isinstance(body.get("usage"), dict) else None
                safe_usage = {k: v for k, v in usage.items() if k in {"prompt_tokens", "completion_tokens", "total_tokens"} and isinstance(v, int)} if usage else None
                response_model = body.get("model", model) if isinstance(body, dict) else model
        except httpx.TimeoutException:
            error = _error(504, "LLM_TIMEOUT", "Groq request timed out.")
            error.detail.update(request_audit={**request_audit, "response": {"status": "timeout"}},
                                http_attempts=1, failed_stage="request")
            raise error from None
        except httpx.RequestError:
            error = _error(502, "LLM_CONNECTION_FAILED", "Could not connect to Groq.")
            error.detail.update(request_audit={**request_audit, "response": {"status": "connection_failed"}},
                                http_attempts=1, failed_stage="request")
            raise error from None
        except httpx.HTTPStatusError as exc:
            # Upstream error bodies can contain prompts or credentials; never echo them.
            if exc.response.status_code in (401, 403):
                error = _error(503, "LLM_AUTH_FAILED", "Groq credentials or model access were rejected.")
                error.detail.update(request_audit={**request_audit, "response": {"status": "http_error", "status_code": exc.response.status_code}},
                                    http_attempts=1, failed_stage="request")
                raise error from None
            if exc.response.status_code == 429:
                error = _error(429, "LLM_RATE_LIMITED", "Groq quota or rate limit exceeded.")
                error.detail.update(request_audit={**request_audit, "response": {"status": "http_error", "status_code": 429}},
                                    http_attempts=1, failed_stage="request")
                raise error from None
            error = _error(502, "LLM_REQUEST_FAILED", "Groq rejected the request or is unavailable.")
            error.detail.update(request_audit={**request_audit, "response": {"status": "http_error", "status_code": exc.response.status_code}},
                                http_attempts=1, failed_stage="request")
            raise error from None
        except ValueError:
            error = _error(502, "LLM_INVALID_RESPONSE", "Groq returned an invalid response.")
            error.detail.update(request_audit={**request_audit, "response": {"status": "invalid_response"}},
                                http_attempts=1, failed_stage="response_parse")
            raise error from None

        try:
            choices = body["choices"]
            if not isinstance(choices, list) or not choices:
                raise ValueError("Missing choices")
            choice = choices[0]
            finish_reason = choice.get("finish_reason")
            stage = "completion_status"
            if finish_reason == "content_filter":
                raise HTTPException(502, detail={"code": "LLM_REFUSED", "message": "Groq refused the request.", "provider": "provider_b", "model": response_model, "failed_stage": stage, "finish_reason": finish_reason, "usage": safe_usage})
            if finish_reason not in ("stop", None):
                raise HTTPException(502, detail={"code": "LLM_INCOMPLETE_RESPONSE", "message": "Groq did not complete the response.", "provider": "provider_b", "model": response_model, "failed_stage": stage, "finish_reason": finish_reason, "usage": safe_usage})
            stage = "json_schema_validation"
            raw = choice["message"]["content"]
            if not isinstance(raw, str):
                raise ValueError("Missing completion text")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("Expected a JSON object")
            summary, claims = parsed["summary"], parsed["claims"]
            if not isinstance(summary, str) or not summary.strip() or not isinstance(claims, list):
                raise ValueError("Invalid summary or claims")
            claims = [GenerationClaim.model_validate(c, strict=True).model_dump() for c in claims]
            response_model = body.get("model", model)
            if not isinstance(response_model, str) or not response_model:
                raise ValueError("Missing response model")
        except ValidationError as exc:
            raise HTTPException(502, detail={"code": "LLM_INVALID_RESPONSE", "message": "Groq returned invalid claims.",
                                             "provider": "provider_b", "model": response_model,
                                             "failed_stage": "claim_schema_validation", "finish_reason": finish_reason,
                                             "usage": safe_usage,
                                             "validation_errors": [{"location": list(e["loc"]), "type": e["type"], "message": e["msg"]} for e in exc.errors(include_input=False)]}) from None
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise HTTPException(502, detail={"code": "LLM_INVALID_RESPONSE", "message": "Groq returned invalid summary/claims data.",
                                             "provider": "provider_b", "model": response_model,
                                             "failed_stage": stage, "finish_reason": finish_reason,
                                             "usage": safe_usage,
                                             "validation_errors": [{"type": type(exc).__name__}]}) from None
        return ProviderResult(provider=self.name, model=response_model, summary=summary,
                              claims=claims, raw_output=raw, generation_config=config,
                              usage=safe_usage, finish_reason=finish_reason,
                              request_timing={"request_started_at": request_started_at,
                                  "request_ended_at": datetime.now(timezone.utc).isoformat(),
                                  "latency_ms": round((time.perf_counter() - request_started) * 1000, 3),
                                  "actual_http_attempts": 1, "http_attempts": 1, "provider_retry_count": 0,
                                  "token_usage_status": "reported" if safe_usage and {"prompt_tokens", "completion_tokens", "total_tokens"}.issubset(safe_usage) else "unknown"},
                              request_audit=complete_request_audit(request_audit, response_id=body.get("id"),
                                  raw_response={"content": raw, "model": response_model}, parsed_response=parsed,
                                  finish_reason=finish_reason, usage=safe_usage,
                                  timing={"latency_ms": round((time.perf_counter() - request_started) * 1000, 3)}))
