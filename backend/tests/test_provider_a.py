"""Mistral adapter contract: metadata and safe structured-output failures."""
import json
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.providers.provider_a import ProviderA, _capture_provider_error
from app.providers.base import common_generation_config


def fake_sdk(monkeypatch, choice, usage=None):
    request = {}
    response = SimpleNamespace(choices=[SimpleNamespace(
        finish_reason=choice["finish_reason"],
        message=SimpleNamespace(content=choice.get("content"), refusal=choice.get("refusal")),
    )], usage=SimpleNamespace(**(usage or {})))

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["base_url"] == "https://api.mistral.ai/v1"
            request["client_kwargs"] = kwargs

        class Chat:
            class Completions:
                @staticmethod
                def create(**kwargs):
                    request.update(kwargs)
                    return response
            completions = Completions()
        chat = Chat()

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=Client))
    return request


def configure(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "test-not-real-key")
    monkeypatch.setenv("MISTRAL_MODEL", "ministral-14b-2512")
    monkeypatch.setenv("GENERATION_TEMPERATURE", "0")
    monkeypatch.setenv("GENERATION_MAX_OUTPUT_TOKENS", "700")
    from app.providers import provider_a
    from app.providers.request_limiter import MistralRequestLimiter
    monkeypatch.setattr(provider_a, "_SHARED_REQUEST_LIMITER", MistralRequestLimiter(min_interval_seconds=0))


def test_length_finish_reason_preserves_safe_provider_metadata(monkeypatch):
    configure(monkeypatch)
    request = fake_sdk(monkeypatch, {"finish_reason": "length", "content": '{"summary":"partial"}'},
                       {"prompt_tokens": 600, "completion_tokens": 700, "total_tokens": 1300})
    with pytest.raises(HTTPException) as caught:
        ProviderA().generate("prompt", {})
    detail = caught.value.detail
    assert detail["code"] == "LLM_INCOMPLETE_RESPONSE"
    assert detail["provider"] == "provider_a" and detail["model"] == "ministral-14b-2512"
    assert detail["failed_stage"] == "completion_status" and detail["finish_reason"] == "length"
    assert detail["usage"]["completion_tokens"] == 700
    assert request["max_tokens"] == 700 and request["temperature"] == 0
    assert request["response_format"]["type"] == "json_schema"
    assert request["response_format"]["json_schema"]["strict"] is True
    assert request["response_format"]["json_schema"]["schema"]["required"] == ["summary", "claims"]
    assert "test-not-real-key" not in str(detail)


def test_mistral_schema_validation_reports_exact_claim_fields(monkeypatch):
    configure(monkeypatch)
    fake_sdk(monkeypatch, {"finish_reason": "stop", "content": json.dumps({
        "summary": "Valid summary.", "claims": [{"text": 123, "supporting_refs": []}],
    })}, {"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32})
    with pytest.raises(HTTPException) as caught:
        ProviderA().generate("prompt", {})
    detail = caught.value.detail
    assert detail["code"] == "LLM_INVALID_RESPONSE"
    assert detail["failed_stage"] == "response_parse"
    assert detail["finish_reason"] == "stop" and detail["usage"]["completion_tokens"] == 12
    assert {tuple(error["location"]) for error in detail["validation_errors"]} >= {
        ("claims", 0, "text"), ("claims", 0, "supporting_refs")}
    assert "input" not in str(detail["validation_errors"])


def test_mistral_parser_preserves_claim_quote_and_reference_text_exactly(monkeypatch):
    configure(monkeypatch)
    exact_claim = "  **UK** sales were GBP 22,416.49.  "
    fake_sdk(monkeypatch, {"finish_reason": "stop", "content": json.dumps({
        "summary": "  **UK** sales were GBP 22,416.49.  ",
        "claims": [{"text": exact_claim, "supporting_refs": [" view-1 "]}],
    })}, {"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32})
    result = ProviderA().generate("prompt", {})
    assert result.summary == "  **UK** sales were GBP 22,416.49.  "
    assert result.claims == [{"text": exact_claim, "supporting_refs": [" view-1 "]}]


def test_mistral_planner_returns_direct_action_json(monkeypatch):
    configure(monkeypatch)
    action_json = json.dumps({"tool": "finish", "arguments": {"reason": "sufficient"}})
    request = fake_sdk(monkeypatch, {"finish_reason": "stop", "content": action_json},
                       {"prompt_tokens": 120, "completion_tokens": 18, "total_tokens": 138})
    result = ProviderA().generate_planner("planner prompt")
    assert json.loads(result.summary) == {"tool": "finish", "arguments": {"reason": "sufficient"}}
    assert result.claims == [] and result.finish_reason == "stop"
    assert result.usage["completion_tokens"] == 18
    assert request["messages"] == [{"role": "user", "content": "planner prompt"}]
    assert result.request_audit["request_body"]["messages"] == request["messages"]
    assert result.request_audit["response"]["raw_response"]["content"] == action_json
    assert result.request_audit["response"]["parsed_response"] == {"tool": "finish", "arguments": {"reason": "sufficient"}}
    assert result.request_audit["limits"]["configured_model_context_limit"]["status"] == "unknown"
    assert "test-not-real-key" not in str(result.request_audit)


def test_shared_limiter_spaces_generation_planner_and_evaluator_across_instances(monkeypatch):
    configure(monkeypatch)
    from app.providers import provider_a
    from app.providers.request_limiter import MistralRequestLimiter

    class FakeClock:
        monotonic_value = 0.0
        origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
        sleeps = []
        starts = []

        def monotonic(self):
            return self.monotonic_value

        def sleep(self, seconds):
            self.sleeps.append(seconds)
            self.monotonic_value += seconds

        def wall_clock(self):
            return self.origin + timedelta(seconds=self.monotonic_value)

    clock = FakeClock()
    monkeypatch.setattr(provider_a, "_SHARED_REQUEST_LIMITER", MistralRequestLimiter(
        min_interval_seconds=40, tokens_per_minute=40_000,
        monotonic=clock.monotonic, sleeper=clock.sleep, wall_clock=clock.wall_clock))

    action_json = json.dumps({"tool": "finish", "arguments": {"reason": "sufficient"}})
    summary_json = json.dumps({"summary": "Supported.", "claims": [{"text": "Supported.", "supporting_refs": ["view_a"]}]})
    class Client:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0
        class Chat:
            class Completions:
                @staticmethod
                def create(**kwargs):
                    clock.starts.append(clock.monotonic())
                    content = summary_json if kwargs["response_format"].get("type") == "json_schema" else action_json
                    return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content, refusal=None))],
                                           usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15))
            completions = Completions()
        chat = Chat()

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=Client))
    first = ProviderA().generate_planner("planner input")
    second = ProviderA().generate_evaluator("evaluator input", {
        "temperature": 0, "max_output_tokens": 100, "version": "test-evaluator"})
    third = ProviderA().generate("generation input", {})

    assert clock.starts == [0.0, 40.0, 80.0]
    assert clock.sleeps == [40.0, 40.0]
    assert [first.request_timing["pacing_wait_seconds"], second.request_timing["pacing_wait_seconds"],
            third.request_timing["pacing_wait_seconds"]] == [0.0, 40.0, 40.0]
    assert first.request_timing["request_started_at"].endswith("00:00:00+00:00")
    assert second.request_timing["reported_usage_tokens"] == 15
    assert third.request_timing["token_usage_status"] == "reported"


def test_unknown_usage_keeps_conservative_token_reservation_until_window_expires():
    from app.providers.request_limiter import MistralRequestLimiter

    class FakeClock:
        now = 0.0
        def sleep(self, seconds): self.now += seconds

    clock = FakeClock()
    limiter = MistralRequestLimiter(min_interval_seconds=0, tokens_per_minute=40_000,
                                    request_overhead_tokens=0, monotonic=lambda: clock.now,
                                    sleeper=clock.sleep)
    limiter.call(lambda: SimpleNamespace(), "x" * 30_000, 0)
    _, second = limiter.call(lambda: SimpleNamespace(), "y" * 10_000, 1)
    assert second["pacing_wait_seconds"] == 60.0
    assert second["token_budget_wait_seconds"] == 60.0
    assert second["token_usage_status"] == "unknown"
    assert second["reported_usage_tokens"] is None


def test_evaluator_transport_uses_its_own_budget_and_disables_sdk_retries(monkeypatch):
    configure(monkeypatch)
    request = fake_sdk(monkeypatch, {"finish_reason": "stop", "content": json.dumps({"claims": []})},
                       {"prompt_tokens": 120, "completion_tokens": 33, "total_tokens": 153})
    config = {"version": "auto-extraction-config-v2-retry-after", "temperature": 0, "max_output_tokens": 1800,
              "response_format": "json_object", "max_provider_retries": 1}
    result = ProviderA().generate_evaluator("extract prompt", config)
    assert request["max_tokens"] == 1800 and request["temperature"] == 0
    assert request["client_kwargs"]["max_retries"] == 0
    assert request["response_format"] == {"type": "json_object"}
    assert result.generation_config["max_output_tokens"] == 1800
    assert result.usage["completion_tokens"] == 33
    assert result.request_audit["request_body"]["messages"] == [{"role": "user", "content": "extract prompt"}]
    assert result.request_audit["request_body"]["max_tokens"] == 1800
    assert result.request_audit["response"]["raw_response"]["content"] == json.dumps({"claims": []})
    assert result.request_audit["serialized_request_utf8_bytes"] > len("extract prompt")
    assert common_generation_config()["max_output_tokens"] == 700


def test_evaluator_retries_429_once_after_bounded_retry_after(monkeypatch):
    configure(monkeypatch)
    from app.providers import provider_a

    response = SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop",
        message=SimpleNamespace(content=json.dumps({"claims": []}), refusal=None))],
        usage=SimpleNamespace(prompt_tokens=20, completion_tokens=10, total_tokens=30))
    class RateLimitError(Exception):
        response = SimpleNamespace(status_code=429, text="rate limited", headers={"Retry-After": "2"})
        body = {"code": "rate_limited"}
    calls = []
    class Client:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0
        class Chat:
            class Completions:
                @staticmethod
                def create(**kwargs):
                    calls.append(kwargs)
                    if len(calls) == 1:
                        raise RateLimitError()
                    return response
            completions = Completions()
        chat = Chat()
    waits = []
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=Client))
    monkeypatch.setattr(provider_a.time, "sleep", waits.append)
    result = ProviderA().generate_evaluator("evaluator prompt", {
        "version": "auto-extraction-config-v2-retry-after", "temperature": 0, "max_output_tokens": 100,
        "response_format": "json_object", "max_provider_retries": 1})
    assert len(calls) == 2 and waits == [2.0]
    assert result.request_timing["actual_http_attempts"] == 2
    assert result.request_timing["provider_retry_count"] == 1
    assert result.request_timing["retry_after_wait_seconds"] == 2.0
    assert result.usage["total_tokens"] == 30


def test_evaluator_does_not_sleep_or_retry_beyond_bounded_retry_after(monkeypatch, tmp_path):
    configure(monkeypatch)
    from app.providers import provider_a
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    class RateLimitError(Exception):
        response = SimpleNamespace(status_code=429, text="rate limited", headers={"Retry-After": "120"})
        body = {"code": "rate_limited"}
    calls, waits = [], []
    class Client:
        def __init__(self, **kwargs): pass
        class Chat:
            class Completions:
                @staticmethod
                def create(**kwargs):
                    calls.append(kwargs)
                    raise RateLimitError()
            completions = Completions()
        chat = Chat()
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=Client))
    monkeypatch.setattr(provider_a.time, "sleep", waits.append)
    with pytest.raises(HTTPException) as caught:
        ProviderA().generate_evaluator("evaluator prompt", {
            "version": "auto-extraction-config-v2-retry-after", "temperature": 0, "max_output_tokens": 100,
            "response_format": "json_object", "max_provider_retries": 1})
    assert caught.value.status_code == 429
    assert len(calls) == 1 and waits == []
    assert caught.value.detail["request_timing"]["actual_http_attempts"] == 1
    assert caught.value.detail["request_timing"]["last_retry_after_seconds"] == 120.0


def test_valid_structured_response_and_markdown_fence_are_accepted(monkeypatch):
    configure(monkeypatch)
    wrapped = "```json\n" + json.dumps({"summary": "Gross value was GBP 100.", "claims": [
        {"text": "Gross value was GBP 100.", "supporting_refs": ["view_1"]},
    ]}) + "\n```"
    fake_sdk(monkeypatch, {"finish_reason": "stop", "content": [{"type": "text", "text": wrapped}]},
             {"prompt_tokens": 50, "completion_tokens": 40, "total_tokens": 90})
    result = ProviderA().generate("prompt", {})
    assert result.summary == "Gross value was GBP 100."
    assert result.claims == [{"text": "Gross value was GBP 100.", "supporting_refs": ["view_1"]}]
    assert result.finish_reason == "stop"


def test_requested_700_limit_is_sent_and_provider_usage_is_not_locally_clipped(monkeypatch):
    configure(monkeypatch)
    request = fake_sdk(monkeypatch, {"finish_reason": "stop", "content": json.dumps({
        "summary": "Gross value is supported.",
        "claims": [{"text": "Gross value is supported.", "supporting_refs": ["view_1"]}],
    })}, {"prompt_tokens": 1491, "completion_tokens": 787, "total_tokens": 2278,
        "completion_tokens_details": SimpleNamespace(reasoning_tokens=87)})
    result = ProviderA().generate("prompt", {})
    assert request["max_tokens"] == 700
    assert result.usage["completion_tokens"] == 787
    assert result.usage["completion_tokens_details"]["reasoning_tokens"] == 87
    assert result.generation_config["max_output_tokens"] == 700


@pytest.mark.parametrize("content,expected_type,location", [
    ("not-json", "json_decode_error", []),
    (json.dumps({"summary": "ok"}), "missing", ["claims"]),
    (json.dumps({"summary": 17, "claims": []}), "string_type", ["summary"]),
    (json.dumps({"summary": "", "claims": []}), "empty", ["summary"]),
    (json.dumps({"summary": "ok", "claims": []}), "empty", ["claims"]),
    (json.dumps({"summary": "ok", "claims": {}}), "list_type", ["claims"]),
    (json.dumps({"summary": "ok", "claims": [{"text": "A claim"}]}), "missing", ["claims", 0, "supporting_refs"]),
])
def test_malformed_and_missing_summary_contract_fields(monkeypatch, content, expected_type, location):
    configure(monkeypatch)
    fake_sdk(monkeypatch, {"finish_reason": "stop", "content": content},
             {"prompt_tokens": 15, "completion_tokens": 8, "total_tokens": 23})
    with pytest.raises(HTTPException) as caught:
        ProviderA().generate("prompt", {})
    errors = caught.value.detail["validation_errors"]
    assert any(error["type"] == expected_type and error["location"] == location for error in errors)


def test_response_parse_failure_raw_capture_is_opt_in_and_local(client_tmp_path, monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv("DATA_DIR", str(client_tmp_path))
    monkeypatch.delenv("MISTRAL_CAPTURE_RAW_RESPONSE", raising=False)
    fake_sdk(monkeypatch, {"finish_reason": "stop", "content": "not-json"})
    with pytest.raises(HTTPException):
        ProviderA().generate("private prompt must not be saved", {})
    assert not list(client_tmp_path.rglob("*.json"))

    monkeypatch.setenv("MISTRAL_CAPTURE_RAW_RESPONSE", "1")
    with pytest.raises(HTTPException) as caught:
        ProviderA().generate("private prompt must not be saved", {})
    diagnostic_id = caught.value.detail["local_diagnostic_id"]
    files = list((client_tmp_path / "provider_diagnostics").glob("*.json"))
    assert len(files) == 1 and diagnostic_id in files[0].name
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert saved["provider_response"]["choice"]["message"]["content"] == "not-json"
    assert "private prompt" not in files[0].read_text(encoding="utf-8")
    assert "test-not-real-key" not in files[0].read_text(encoding="utf-8")


def test_provider_http_error_capture_is_sanitized_and_keeps_diagnostic_headers(client_tmp_path, monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv("DATA_DIR", str(client_tmp_path))
    error = SimpleNamespace(
        body={"code": "rate_limit_exceeded", "message": "Too many tokens", "api_key": "never-save"},
        response=SimpleNamespace(status_code=429, text='{"code":"rate_limit_exceeded"}', headers={
            "x-request-id": "req-safe-123", "Retry-After": "17", "x-ratelimit-remaining-tokens": "0",
            "authorization": "Bearer never-save",
        }),
    )
    diagnostic_id = _capture_provider_error(error, "ministral-14b-2512", "request")
    saved = json.loads((client_tmp_path / "provider_diagnostics" / f"{diagnostic_id}.json").read_text(encoding="utf-8"))
    assert saved["status"] == 429 and saved["provider_error_code"] == "rate_limit_exceeded"
    assert saved["provider_error_message"] == "Too many tokens"
    assert saved["request_id"] == "req-safe-123"
    assert saved["headers"]["retry-after"] == "17"
    assert saved["headers"]["x-ratelimit-remaining-tokens"] == "0"
    assert "authorization" not in saved["headers"]
    assert saved["provider_error_body"]["api_key"] == "[REDACTED]"
    assert "never-save" not in json.dumps(saved)


def test_planner_429_is_captured_with_status_body_and_reset_headers(client_tmp_path, monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv("DATA_DIR", str(client_tmp_path))

    class RateLimitError(Exception):
        body = {"code": "rate_limit_exceeded", "message": "Too many tokens"}
        response = SimpleNamespace(status_code=429, text='{"code":"rate_limit_exceeded"}', headers={
            "Retry-After": "17", "x-ratelimit-limit-tokens": "100000",
            "x-ratelimit-remaining-tokens": "0", "x-ratelimit-reset-tokens": "2s",
            "x-request-id": "req-planner-429",
        })

    calls = []
    class Client:
        def __init__(self, **kwargs):
            assert kwargs["max_retries"] == 0

        class Chat:
            class Completions:
                @staticmethod
                def create(**kwargs):
                    calls.append(kwargs)
                    raise RateLimitError()
            completions = Completions()
        chat = Chat()

    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=Client))
    with pytest.raises(HTTPException) as caught:
        ProviderA().generate_planner("planner prompt")
    detail = caught.value.detail
    assert len(calls) == 1 and detail["code"] == "LLM_RATE_LIMITED"
    assert detail["status"] == 429 and detail["provider_error_code"] == "rate_limit_exceeded"
    assert detail["provider_error_message"] == "Too many tokens"
    assert detail["headers"]["retry-after"] == "17"
    assert detail["headers"]["x-ratelimit-reset-tokens"] == "2s"
    assert detail["local_diagnostic_id"].startswith("diag_")
    assert detail["http_attempts"] == 1
    assert detail["request_timing"]["actual_http_attempts"] == 1
    assert detail["request_timing"]["request_started_at"]
    assert detail["request_timing"]["token_usage_status"] == "unknown"
    saved = json.loads((client_tmp_path / "provider_diagnostics" / f"{detail['local_diagnostic_id']}.json").read_text(encoding="utf-8"))
    assert saved["request_timing"] == detail["request_timing"]


@pytest.fixture
def client_tmp_path(tmp_path):
    return tmp_path / "local-data"
