"""Mistral Provider A adapter."""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from fastapi import HTTPException
from .base import ProviderResult, build_request_audit, complete_request_audit, common_generation_config
from ..storage import get_json, new_id, put_json
from .request_limiter import (TokenBudgetExceeded,
                              create_shared_limiter_from_environment)


_SHARED_REQUEST_LIMITER = create_shared_limiter_from_environment()


def _paced_completion(client, prompt: str, max_output_tokens: int, provider_model: str, stage: str, **request_args):
    try:
        started = time.perf_counter()
        response, timing = _SHARED_REQUEST_LIMITER.call(
            lambda: client.chat.completions.create(**request_args), prompt, max_output_tokens)
        timing["request_ended_at"] = datetime.now(timezone.utc).isoformat()
        timing["adapter_latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
        return response, timing
    except TokenBudgetExceeded as exc:
        raise HTTPException(429, detail={"code": "LLM_LOCAL_TOKEN_BUDGET_EXCEEDED",
            "provider": "provider_a", "model": provider_model, "failed_stage": stage,
            "request_timing": exc.request_timing, "http_attempts": 0,
            "usage": None, "usage_status": "unknown"}) from None


def _retry_after_seconds(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = {str(key).lower(): str(value).strip() for key, value in (getattr(response, "headers", {}) or {}).items()}
    if "retry-after-ms" in headers:
        try:
            return max(0.0, float(headers["retry-after-ms"]) / 1000.0)
        except ValueError:
            pass
    value = headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            target = parsedate_to_datetime(value)
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def _merge_attempt_timings(timings: list[dict], retry_wait: float, retry_after_seconds: float | None = None) -> dict | None:
    if not timings:
        return None
    merged = dict(timings[-1])
    additive = ("pacing_wait_seconds", "request_interval_wait_seconds", "token_budget_wait_seconds",
                "estimated_input_token_reservation", "estimated_output_token_reservation",
                "estimated_token_reservation")
    for key in additive:
        if any(isinstance(item.get(key), (int, float)) for item in timings):
            merged[key] = sum(float(item.get(key, 0) or 0) for item in timings)
    merged["actual_http_attempts"] = sum(int(item.get("actual_http_attempts", 0) or 0) for item in timings)
    merged["http_attempts"] = merged["actual_http_attempts"]
    merged["sdk_max_retries"] = 0
    merged["request_started_at"] = timings[0].get("request_started_at")
    merged["provider_retry_count"] = max(0, len(timings) - 1)
    merged["retry_after_wait_seconds"] = round(retry_wait, 6)
    if any(isinstance(item.get("adapter_latency_ms"), (int, float)) for item in timings):
        merged["adapter_latency_ms"] = sum(float(item.get("adapter_latency_ms", 0) or 0) for item in timings) + retry_wait * 1000
    merged["request_ended_at"] = timings[-1].get("request_ended_at")
    if retry_after_seconds is not None:
        merged["last_retry_after_seconds"] = round(retry_after_seconds, 6)
    return merged


def _evaluator_completion(client, prompt: str, max_output_tokens: int, provider_model: str,
                          max_retries: int, **request_args):
    """Retry evaluator calls only for 429s with an explicit bounded Retry-After."""
    timings: list[dict] = []
    retry_wait = 0.0
    last_retry_after = None
    for retry_index in range(max_retries + 1):
        try:
            response, timing = _paced_completion(client, prompt, max_output_tokens, provider_model,
                                                 "request", **request_args)
            timings.append(timing)
            return response, _merge_attempt_timings(timings, retry_wait, last_retry_after)
        except Exception as exc:
            timing = getattr(exc, "mistral_request_timing", None)
            if timing:
                timings.append(timing)
            response_obj = getattr(exc, "response", None)
            status = getattr(response_obj, "status_code", None)
            delay = _retry_after_seconds(exc) if status == 429 else None
            if status == 429 and retry_index < max_retries and delay is not None and delay <= 60.0:
                last_retry_after = delay
                if delay:
                    time.sleep(delay)
                    retry_wait += delay
                continue
            merged = _merge_attempt_timings(timings, retry_wait, delay if status == 429 else last_retry_after)
            if merged:
                try:
                    setattr(exc, "mistral_request_timing", merged)
                except Exception:
                    pass
            raise


_SAFE_ERROR_HEADERS = ("retry-after", "retry-after-ms", "x-request-id", "request-id",
                       "x-ratelimit-limit-requests", "x-ratelimit-remaining-requests",
                       "x-ratelimit-reset-requests", "x-ratelimit-limit-tokens",
                       "x-ratelimit-remaining-tokens", "x-ratelimit-reset-tokens")


def _capture_provider_error(exc: Exception, model: str, stage: str,
                            request_timing: dict | None = None) -> str | None:
    """Persist bounded provider error details and an explicit header allowlist only."""
    response = getattr(exc, "response", None)
    if response is None:
        return None
    headers = getattr(response, "headers", {}) or {}
    normalized_headers = {str(key).lower(): value for key, value in headers.items()}
    safe_headers = {key: str(normalized_headers[key])[:500] for key in _SAFE_ERROR_HEADERS if key in normalized_headers}
    body = getattr(exc, "body", None)
    if body is None:
        body = getattr(response, "text", None)
    if not isinstance(body, (dict, list, str, int, float, bool, type(None))):
        body = str(body)
    if isinstance(body, str):
        body = body[:8000]
        api_key = os.getenv("MISTRAL_API_KEY", "").strip()
        if api_key:
            body = body.replace(api_key, "[REDACTED]")
        body = re.sub(r"(?i)(bearer\s+)[^\s\"']+", r"\1[REDACTED]", body)
        body = re.sub(r'(?i)("(?:api[_-]?key|authorization|token|secret|password)"\s*:\s*)"[^"]*"', r'\1"[REDACTED]"', body)
    elif isinstance(body, (dict, list)):
        body = json.loads(json.dumps(body, default=str))
        def redact(value):
            if isinstance(value, dict):
                return {k: ("[REDACTED]" if re.search(r"(?i)api[_-]?key|authorization|token|secret|password", str(k)) else redact(v))
                        for k, v in value.items()}
            if isinstance(value, list):
                return [redact(v) for v in value]
            return value
        body = redact(body)
    error = body if isinstance(body, dict) else {}
    diagnostic_id = new_id("diag")
    try:
        put_json("provider_diagnostics", diagnostic_id, {
            "diagnostic_id": diagnostic_id, "provider": "provider_a", "model": model,
            "failed_stage": stage, "status": getattr(response, "status_code", None),
            "provider_error_code": error.get("code") or error.get("type"),
            "provider_error_message": error.get("message") or error.get("detail"),
            "provider_error_body": body, "request_id": safe_headers.get("x-request-id") or safe_headers.get("request-id"),
            "headers": safe_headers, "request_timing": request_timing,
        })
    except (OSError, TypeError, ValueError):
        return None
    return diagnostic_id


class _OutputContractError(ValueError):
    def __init__(self, location: list[str | int], error_type: str, message: str, errors: list[dict] | None = None):
        super().__init__(message)
        self.location = location
        self.error_type = error_type
        self.safe_message = message
        self.errors = errors or [{"location": location, "type": error_type, "message": message}]


SUMMARY_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "claims": {"type": "array", "items": {
            "type": "object",
            "properties": {"text": {"type": "string"}, "supporting_refs": {"type": "array", "items": {"type": "string"}}},
            "required": ["text", "supporting_refs"], "additionalProperties": False,
        }},
    },
    "required": ["summary", "claims"],
    "additionalProperties": False,
}


def _capture_local_response(model: str, stage: str, finish_reason: str | None, usage: dict | None, content: Any) -> str | None:
    """Opt-in raw completion capture under the configured local DATA_DIR only."""
    if os.getenv("MISTRAL_CAPTURE_RAW_RESPONSE", "").strip().lower() not in {"1", "true", "yes"}:
        return None
    diagnostic_id = new_id("diag")
    try:
        put_json("provider_diagnostics", diagnostic_id, {
            "diagnostic_id": diagnostic_id, "provider": "provider_a", "model": model,
            "failed_stage": stage, "finish_reason": finish_reason, "usage": usage,
            "provider_response": {"choice": {"finish_reason": finish_reason,
                                               "message": {"content": content}}, "usage": usage},
        })
    except (OSError, TypeError, ValueError):
        return None
    return diagnostic_id


def _completion_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts: list[str] = []
        for index, part in enumerate(content):
            if isinstance(part, str):
                texts.append(part)
                continue
            if hasattr(part, "model_dump"):
                part = part.model_dump()
            if isinstance(part, dict) and part.get("type") in {"text", "output_text"} and isinstance(part.get("text"), str):
                texts.append(part["text"])
                continue
            raise _OutputContractError(["message", "content", index], "unsupported_content_part", "Completion contains a non-text content part.")
        if texts:
            return "".join(texts)
    raise _OutputContractError(["message", "content"], "missing_completion_text", "Completion text is missing or has an unsupported structure.")


def _parse_summary(content: Any) -> tuple[dict, str]:
    raw_output = _completion_text(content)
    candidate = raw_output.strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", candidate, flags=re.IGNORECASE | re.DOTALL)
    if fence:
        candidate = fence.group(1).strip()
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise _OutputContractError([], "json_decode_error", f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}.") from None
    if not isinstance(parsed, dict):
        raise _OutputContractError([], "invalid_object_type", "The JSON root must be an object.")
    errors = []
    for required in ("summary", "claims"):
        if required not in parsed:
            errors.append({"location": [required], "type": "missing", "message": "Field is required."})
    if set(parsed) - {"summary", "claims"}:
        errors.extend({"location": [key], "type": "extra_forbidden", "message": "Unexpected field."} for key in sorted(set(parsed) - {"summary", "claims"}))
    summary = parsed.get("summary")
    claims = parsed.get("claims")
    if "summary" in parsed and not isinstance(summary, str):
        errors.append({"location": ["summary"], "type": "string_type", "message": "Summary must be a string."})
    elif isinstance(summary, str) and not summary.strip():
        errors.append({"location": ["summary"], "type": "empty", "message": "Summary must not be empty."})
    if "claims" in parsed and not isinstance(claims, list):
        errors.append({"location": ["claims"], "type": "list_type", "message": "Claims must be an array."})
    elif isinstance(claims, list):
        if not claims:
            errors.append({"location": ["claims"], "type": "empty", "message": "At least one supported claim is required."})
        for index, claim in enumerate(claims):
            if not isinstance(claim, dict):
                errors.append({"location": ["claims", index], "type": "object_type", "message": "Claim must be an object."})
                continue
            for key in ("text", "supporting_refs"):
                if key not in claim:
                    errors.append({"location": ["claims", index, key], "type": "missing", "message": "Field is required."})
            if set(claim) - {"text", "supporting_refs"}:
                errors.extend({"location": ["claims", index, key], "type": "extra_forbidden", "message": "Unexpected field."} for key in sorted(set(claim) - {"text", "supporting_refs"}))
            if "text" in claim and (not isinstance(claim["text"], str) or not claim["text"].strip()):
                errors.append({"location": ["claims", index, "text"], "type": "string_type_or_empty", "message": "Claim text must be a non-empty string."})
            refs = claim.get("supporting_refs")
            if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
                errors.append({"location": ["claims", index, "supporting_refs"], "type": "reference_list", "message": "Each claim needs one or more non-empty reference IDs."})
    if errors:
        raise _OutputContractError([], "schema_validation", "Completion does not match the summary response schema.", errors) from None
    return parsed, raw_output


class ProviderA:
    """Provider A backed by the Mistral Chat Completions API."""

    name = "provider_a"

    def generate_evaluator(self, prompt: str, evaluator_config: dict[str, Any]) -> ProviderResult:
        """JSON evaluator request with its own limits and a bounded 429 retry."""
        api_key = os.getenv("MISTRAL_API_KEY", "").strip()
        model = (os.getenv("AUTO_EVALUATOR_MODEL") or os.getenv("MISTRAL_MODEL", "ministral-14b-2512")).strip()
        if not api_key or not model:
            raise HTTPException(503, detail={"code": "LLM_NOT_CONFIGURED", "provider": self.name,
                                             "model": model or None, "failed_stage": "configuration"})
        config = {"temperature": evaluator_config["temperature"],
                  "max_output_tokens": evaluator_config["max_output_tokens"],
                  "config_version": evaluator_config["version"]}
        finish_reason = None
        usage = None
        request_timing = None
        request_body = {"model": model, "temperature": config["temperature"], "max_tokens": config["max_output_tokens"],
                        "messages": [{"role": "user", "content": prompt}], "response_format": {"type": "json_object"}}
        request_audit = build_request_audit(self.name, model, request_body)
        stage = "request"
        try:
            from openai import OpenAI
            client = OpenAI(api_key=api_key, base_url="https://api.mistral.ai/v1", timeout=45.0, max_retries=0)
            response, request_timing = _evaluator_completion(client, prompt, config["max_output_tokens"], model,
                max_retries=min(1, max(0, int(evaluator_config.get("max_provider_retries", 0)))),
                model=model, temperature=config["temperature"], max_tokens=config["max_output_tokens"],
                messages=[{"role": "user", "content": prompt}], response_format={"type": "json_object"})
            usage_obj = getattr(response, "usage", None)
            if usage_obj is not None:
                usage = {k: v for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                         if isinstance((v := getattr(usage_obj, k, None)), int)}
                usage = usage or None
            if not response.choices:
                raise ValueError("Missing choices")
            choice = response.choices[0]
            finish_reason = choice.finish_reason
            stage = "completion_status"
            if finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
                raise HTTPException(502, detail={"code": "LLM_REFUSED", "provider": self.name, "model": model,
                                                 "failed_stage": stage, "finish_reason": finish_reason, "usage": usage,
                                                 "generation_config": config, "request_timing": request_timing,
                                                 "http_attempts": request_timing["actual_http_attempts"]})
            if finish_reason not in ("stop", None):
                raise HTTPException(502, detail={"code": "LLM_INCOMPLETE_RESPONSE", "provider": self.name, "model": model,
                                                 "failed_stage": stage, "finish_reason": finish_reason, "usage": usage,
                                                 "generation_config": config})
            stage = "evaluator_json_parse"
            raw = choice.message.content
            parsed = json.loads(raw) if isinstance(raw, str) else None
            if not isinstance(parsed, dict):
                raise ValueError("Expected JSON object")
            request_audit = complete_request_audit(request_audit, response_id=getattr(response, "id", None),
                raw_response={"content": raw}, parsed_response=parsed, finish_reason=finish_reason, usage=usage, timing=request_timing)
            return ProviderResult(self.name, model, raw, [], raw, config, usage, finish_reason, request_timing, request_audit)
        except HTTPException as exc:
            if isinstance(exc.detail, dict):
                exc.detail.setdefault("request_audit", request_audit)
            raise
        except (ValueError, TypeError, AttributeError, KeyError, IndexError) as exc:
            raise HTTPException(502, detail={"code": "LLM_INVALID_RESPONSE", "provider": self.name, "model": model,
                                             "failed_stage": stage, "finish_reason": finish_reason, "usage": usage,
                                             "generation_config": config, "request_timing": request_timing,
                                             "http_attempts": (request_timing or {}).get("actual_http_attempts", 0),
                                             "validation_errors": [{"type": type(exc).__name__}]}) from None
        except Exception as exc:
            error_name = type(exc).__name__
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if error_name in {"APITimeoutError", "Timeout", "TimeoutError"}:
                code, http_status = "LLM_TIMEOUT", 504
            elif error_name in {"APIConnectionError", "ConnectError", "ConnectionError"}:
                code, http_status = "LLM_CONNECTION_FAILED", 502
            elif status in (401, 403) or error_name in {"AuthenticationError", "PermissionDeniedError"}:
                code, http_status = "LLM_AUTH_FAILED", 503
            elif status == 429 or error_name == "RateLimitError":
                code, http_status = "LLM_RATE_LIMITED", 429
            else:
                code, http_status = "LLM_REQUEST_FAILED", 502
            request_timing = getattr(exc, "mistral_request_timing", None)
            diagnostic_id = _capture_provider_error(exc, model, stage, request_timing)
            raise HTTPException(http_status, detail={"code": code, "provider": self.name, "model": model,
                                                     "failed_stage": stage, "finish_reason": finish_reason,
                                                     "usage": usage, "generation_config": config,
                                                     "local_diagnostic_id": diagnostic_id,
                                                     "request_timing": request_timing,
                                                     "request_audit": request_audit,
                                                     "http_attempts": (request_timing or {}).get("actual_http_attempts", 0)}) from None

    def generate_planner(self, prompt: str) -> ProviderResult:
        """Return direct planner JSON instead of wrapping an action as summary text."""
        api_key = os.getenv("MISTRAL_API_KEY", "").strip()
        model = os.getenv("MISTRAL_MODEL", "ministral-14b-2512").strip()
        if not api_key or not model:
            raise HTTPException(503, detail={"code": "LLM_NOT_CONFIGURED", "provider": self.name,
                                             "model": model or None, "failed_stage": "configuration"})
        config = common_generation_config()
        finish_reason = None
        usage = None
        request_timing = None
        stage = "request"
        request_body = {"model": model, "temperature": config["temperature"], "max_tokens": config["max_output_tokens"],
                        "messages": [{"role": "user", "content": prompt}], "response_format": {"type": "json_object"}}
        request_audit = build_request_audit(self.name, model, request_body)
        try:
            from openai import OpenAI
            client = OpenAI(api_key=api_key, base_url="https://api.mistral.ai/v1", timeout=45.0, max_retries=0)
            response, request_timing = _paced_completion(client, prompt, config["max_output_tokens"], model, stage,
                model=model, temperature=config["temperature"], max_tokens=config["max_output_tokens"],
                messages=[{"role": "user", "content": prompt}], response_format={"type": "json_object"},
            )
            usage_data = getattr(response, "usage", None)
            if usage_data is not None:
                usage = {key: value for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                         if isinstance((value := getattr(usage_data, key, None)), int)}
                usage = usage or None
            if not response.choices:
                raise ValueError("Missing choices")
            choice = response.choices[0]
            finish_reason = choice.finish_reason
            stage = "completion_status"
            if finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
                raise HTTPException(502, detail={"code": "LLM_REFUSED", "provider": self.name, "model": model,
                                                 "failed_stage": stage, "finish_reason": finish_reason, "usage": usage})
            if finish_reason not in ("stop", None):
                raise HTTPException(502, detail={"code": "LLM_INCOMPLETE_RESPONSE", "provider": self.name, "model": model,
                                                 "failed_stage": stage, "finish_reason": finish_reason, "usage": usage,
                                                 "request_timing": request_timing,
                                                 "http_attempts": request_timing["actual_http_attempts"]})
            stage = "planner_json_parse"
            raw = choice.message.content
            parsed = json.loads(raw) if isinstance(raw, str) else None
            if not isinstance(parsed, dict):
                raise ValueError("Expected a JSON object")
            request_audit = complete_request_audit(request_audit, response_id=getattr(response, "id", None),
                raw_response={"content": raw}, parsed_response=parsed, finish_reason=finish_reason, usage=usage, timing=request_timing)
            return ProviderResult(self.name, model, raw, [], raw, config, usage, finish_reason, request_timing, request_audit)
        except HTTPException as exc:
            if isinstance(exc.detail, dict):
                exc.detail.setdefault("request_audit", request_audit)
            raise
        except (ValueError, TypeError, AttributeError, KeyError, IndexError) as exc:
            raise HTTPException(502, detail={"code": "LLM_INVALID_RESPONSE", "provider": self.name, "model": model,
                                             "failed_stage": stage, "finish_reason": finish_reason, "usage": usage,
                                             "request_timing": request_timing,
                                             "http_attempts": (request_timing or {}).get("actual_http_attempts", 0),
                                             "validation_errors": [{"type": type(exc).__name__}]}) from None
        except Exception as exc:
            error_name = type(exc).__name__
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if error_name in {"APITimeoutError", "Timeout", "TimeoutError"}:
                code, http_status = "LLM_TIMEOUT", 504
            elif error_name in {"APIConnectionError", "ConnectError", "ConnectionError"}:
                code, http_status = "LLM_CONNECTION_FAILED", 502
            elif status in (401, 403) or error_name in {"AuthenticationError", "PermissionDeniedError"}:
                code, http_status = "LLM_AUTH_FAILED", 503
            elif status == 429 or error_name == "RateLimitError":
                code, http_status = "LLM_RATE_LIMITED", 429
            else:
                code, http_status = "LLM_REQUEST_FAILED", 502
            request_timing = getattr(exc, "mistral_request_timing", None)
            diagnostic_id = _capture_provider_error(exc, model, stage, request_timing)
            captured = {}
            if diagnostic_id:
                try:
                    saved = get_json("provider_diagnostics", diagnostic_id)
                    captured = {key: saved[key] for key in (
                        "status", "provider_error_code", "provider_error_message",
                        "provider_error_body", "headers", "request_id", "request_timing") if key in saved}
                except (HTTPException, OSError, ValueError):
                    pass
            raise HTTPException(http_status, detail={"code": code, "provider": self.name, "model": model,
                                                     "failed_stage": stage, "finish_reason": finish_reason,
                                                     "usage": usage, "local_diagnostic_id": diagnostic_id,
                                                     "request_timing": request_timing,
                                                     "request_audit": request_audit,
                                                     "http_attempts": (request_timing or {}).get("actual_http_attempts", 0),
                                                     **captured}) from None

    def generate(
        self,
        prompt: str,
        payload: dict[str, Any],
    ) -> ProviderResult:
        del payload

        api_key = os.getenv("MISTRAL_API_KEY", "").strip()

        if not api_key:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "LLM_NOT_CONFIGURED",
                    "message": "Set MISTRAL_API_KEY.",
                },
            )

        model = os.getenv("MISTRAL_MODEL", "ministral-14b-2512").strip()
        if not model:
            raise HTTPException(
                status_code=503,
                detail={"code": "LLM_NOT_CONFIGURED", "message": "MISTRAL_MODEL must not be empty."},
            )

        config = common_generation_config()
        stage = "request"
        finish_reason = None
        usage = None
        request_timing = None
        request_body = {"model": model, "temperature": config["temperature"], "max_tokens": config["max_output_tokens"],
                        "messages": [{"role": "user", "content": prompt}],
                        "response_format": {"type": "json_schema", "json_schema": {
                            "name": "retail_summary", "strict": True, "schema": SUMMARY_RESPONSE_SCHEMA}}}
        request_audit = build_request_audit(self.name, model, request_body)

        try:
            from openai import OpenAI

            client = OpenAI(
                api_key=api_key,
                base_url="https://api.mistral.ai/v1",
                timeout=45.0,
                max_retries=0,
            )

            response, request_timing = _paced_completion(client, prompt, config["max_output_tokens"], model, stage,
                model=model,
                temperature=config["temperature"],
                max_tokens=config["max_output_tokens"],
                messages=[
                    {
                        "role": "user",
                        "content": prompt,
                    }
                ],
                response_format={"type": "json_schema", "json_schema": {
                    "name": "retail_summary", "strict": True, "schema": SUMMARY_RESPONSE_SCHEMA,
                }},
            )

            choices = response.choices
            usage_data = getattr(response, "usage", None)
            if usage_data is not None:
                usage = {
                    key: value
                    for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                    if isinstance((value := getattr(usage_data, key, None)), int)
                }
                usage = usage or None
                details = getattr(usage_data, "completion_tokens_details", None)
                if details is not None:
                    details = details.model_dump() if hasattr(details, "model_dump") else vars(details) if hasattr(details, "__dict__") else details
                    if isinstance(details, dict):
                        safe_details = {key: value for key, value in details.items()
                                        if key in {"reasoning_tokens", "accepted_prediction_tokens", "rejected_prediction_tokens"}
                                        and isinstance(value, int)}
                        if safe_details:
                            usage["completion_tokens_details"] = safe_details
            if not choices:
                raise ValueError("Missing choices")
            choice = choices[0]
            finish_reason = choice.finish_reason
            stage = "completion_status"
            if finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
                diagnostic_id = _capture_local_response(model, stage, finish_reason, usage, choice.message.content)
                detail = {"code": "LLM_REFUSED", "message": "Mistral refused the request.",
                          "provider": self.name, "model": model, "failed_stage": stage,
                          "finish_reason": finish_reason, "usage": usage, "generation_config": config,
                          "request_timing": request_timing, "http_attempts": request_timing["actual_http_attempts"]}
                if diagnostic_id:
                    detail["local_diagnostic_id"] = diagnostic_id
                raise HTTPException(
                    status_code=502,
                    detail=detail,
                )
            if finish_reason not in ("stop", None):
                diagnostic_id = _capture_local_response(model, stage, finish_reason, usage, choice.message.content)
                detail = {"code": "LLM_INCOMPLETE_RESPONSE", "message": "Mistral did not complete the response.",
                          "provider": self.name, "model": model, "failed_stage": stage,
                          "finish_reason": finish_reason, "usage": usage, "generation_config": config,
                          "request_timing": request_timing, "http_attempts": request_timing["actual_http_attempts"],
                          "provider_usage_exceeds_requested_max": bool(usage and usage.get("completion_tokens", 0) > config["max_output_tokens"])}
                if diagnostic_id:
                    detail["local_diagnostic_id"] = diagnostic_id
                raise HTTPException(
                    status_code=502,
                    detail=detail,
                )
            stage = "response_parse"
            try:
                parsed, raw_output = _parse_summary(choice.message.content)
            except _OutputContractError as exc:
                diagnostic_id = _capture_local_response(model, stage, finish_reason, usage, choice.message.content)
                detail = {"code": "LLM_INVALID_RESPONSE", "message": "Mistral returned a response outside the summary contract.",
                          "provider": self.name, "model": model, "failed_stage": stage,
                          "finish_reason": finish_reason, "usage": usage,
                          "generation_config": config,
                          "request_timing": request_timing, "http_attempts": request_timing["actual_http_attempts"],
                          "provider_usage_exceeds_requested_max": bool(usage and usage.get("completion_tokens", 0) > config["max_output_tokens"]),
                          "validation_errors": exc.errors}
                if diagnostic_id:
                    detail["local_diagnostic_id"] = diagnostic_id
                raise HTTPException(502, detail=detail) from None
            summary = parsed["summary"]
            # Keep quote/reference bytes intact so downstream exact binding can reject altered whitespace/IDs.
            claims = [{"text": claim["text"], "supporting_refs": list(claim["supporting_refs"])}
                      for claim in parsed["claims"]]

            return ProviderResult(
                provider=self.name,
                model=model,
                summary=summary,
                claims=claims,
                raw_output=raw_output,
                generation_config=config,
                usage=usage,
                finish_reason=finish_reason,
                request_timing=request_timing,
                request_audit=complete_request_audit(request_audit, response_id=getattr(response, "id", None),
                    raw_response={"content": raw_output}, parsed_response=parsed, finish_reason=finish_reason,
                    usage=usage, timing=request_timing),
            )

        except HTTPException as exc:
            if isinstance(exc.detail, dict):
                exc.detail.setdefault("request_audit", request_audit)
            raise
        except (ValueError, TypeError, AttributeError, KeyError, IndexError) as exc:
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "LLM_INVALID_RESPONSE",
                    "message": "Mistral returned an invalid response.",
                    "provider": self.name, "model": model, "failed_stage": stage,
                    "finish_reason": finish_reason, "usage": usage, "generation_config": config,
                    "request_timing": request_timing,
                    "http_attempts": (request_timing or {}).get("actual_http_attempts", 0),
                    "validation_errors": [{"location": [], "type": type(exc).__name__, "message": "Provider response shape could not be read."}],
                },
            ) from None
        except Exception as exc:
            # Class names and status codes are used only to classify SDK errors;
            # upstream messages and response bodies are never returned.
            error_name = type(exc).__name__
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if error_name in {"APITimeoutError", "Timeout", "TimeoutError"}:
                code, http_status, message = "LLM_TIMEOUT", 504, "Mistral request timed out."
            elif error_name in {"APIConnectionError", "ConnectError", "ConnectionError"}:
                code, http_status, message = "LLM_CONNECTION_FAILED", 502, "Could not connect to Mistral."
            elif status in (401, 403) or error_name in {"AuthenticationError", "PermissionDeniedError"}:
                code, http_status, message = "LLM_AUTH_FAILED", 503, "Mistral credentials or model access were rejected."
            elif status == 429 or error_name == "RateLimitError":
                code, http_status, message = "LLM_RATE_LIMITED", 429, "Mistral quota or rate limit exceeded."
            elif status is not None or error_name in {"BadRequestError", "APIStatusError"}:
                code, http_status, message = "LLM_REQUEST_FAILED", 502, "Mistral rejected the request or is unavailable."
            else:
                code, http_status, message = "LLM_REQUEST_FAILED", 502, "Mistral request failed."
            request_timing = getattr(exc, "mistral_request_timing", None)
            diagnostic_id = _capture_provider_error(exc, model, stage, request_timing)
            raise HTTPException(
                status_code=http_status,
                detail={"code": code, "message": message, "provider": self.name,
                        "model": model, "failed_stage": stage,
                        "finish_reason": finish_reason, "usage": usage, "generation_config": config,
                        "local_diagnostic_id": diagnostic_id, "request_timing": request_timing,
                        "http_attempts": (request_timing or {}).get("actual_http_attempts", 0)},
            ) from None
