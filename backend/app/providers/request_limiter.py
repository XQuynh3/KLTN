"""Process-wide pacing and conservative token reservations for Mistral requests."""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import os
import threading
import time
from typing import Callable


class TokenBudgetExceeded(Exception):
    def __init__(self, request_timing: dict):
        super().__init__("Estimated request exceeds the configured Mistral tokens-per-minute budget.")
        self.request_timing = request_timing


class MistralRequestLimiter:
    """Serialize Mistral request starts and reserve tokens in a rolling 60s window."""

    def __init__(self, min_interval_seconds=40.0, tokens_per_minute=40_000,
                 *, monotonic: Callable[[], float] = time.monotonic,
                 sleeper: Callable[[float], None] = time.sleep,
                 wall_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 request_overhead_tokens=256):
        if min_interval_seconds < 0 or tokens_per_minute <= 0 or request_overhead_tokens < 0:
            raise ValueError("Invalid Mistral request limiter configuration.")
        self.min_interval_seconds = float(min_interval_seconds)
        self.tokens_per_minute = int(tokens_per_minute)
        self.request_overhead_tokens = int(request_overhead_tokens)
        self._monotonic = monotonic
        self._sleep = sleeper
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._last_start: float | None = None
        self._reservations: deque[dict] = deque()

    @staticmethod
    def _reported_total_tokens(response):
        usage = getattr(response, "usage", None)
        value = getattr(usage, "total_tokens", None) if usage is not None else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    def _token_wait(self, now: float, reserve: int) -> float:
        total = sum(item["tokens"] for item in self._reservations)
        if total + reserve <= self.tokens_per_minute:
            return 0.0
        for item in self._reservations:
            total -= item["tokens"]
            if total + reserve <= self.tokens_per_minute:
                return max(0.0, item["started"] + 60.0 - now)
        return max(0.0, self._reservations[0]["started"] + 60.0 - now) if self._reservations else 0.0

    def call(self, operation: Callable, prompt: str, max_output_tokens: int):
        # UTF-8 byte count is a deliberately conservative prompt-token upper bound;
        # include message/schema overhead and the full output allowance. No input is truncated.
        input_reservation = len(prompt.encode("utf-8")) + self.request_overhead_tokens
        reserve = input_reservation + max(0, int(max_output_tokens))
        if reserve > self.tokens_per_minute:
            raise TokenBudgetExceeded({
                "actual_http_attempts": 0, "http_attempts": 0, "sdk_max_retries": 0,
                "request_started_at": None, "pacing_wait_seconds": 0.0,
                "request_interval_wait_seconds": 0.0, "token_budget_wait_seconds": 0.0,
                "estimated_input_token_reservation": input_reservation,
                "estimated_output_token_reservation": max(0, int(max_output_tokens)),
                "estimated_token_reservation": reserve, "tokens_per_minute_limit": self.tokens_per_minute,
                "token_usage_status": "unknown", "reported_usage_tokens": None,
                "recent_reserved_tokens_before_request": None,
                "local_budget_rejected": True,
            })

        with self._lock:
            wait_total = interval_wait_total = token_wait_total = 0.0
            while True:
                now = self._monotonic()
                while self._reservations and now - self._reservations[0]["started"] >= 60.0:
                    self._reservations.popleft()
                interval_wait = max(0.0, self._last_start + self.min_interval_seconds - now) if self._last_start is not None else 0.0
                token_wait = self._token_wait(now, reserve)
                wait = max(interval_wait, token_wait)
                if wait <= 0:
                    break
                self._sleep(wait)
                wait_total += wait
                if interval_wait >= token_wait:
                    interval_wait_total += wait
                else:
                    token_wait_total += wait

            started = self._monotonic()
            self._last_start = started
            reservation = {"started": started, "tokens": reserve}
            self._reservations.append(reservation)
            recent_reserved = sum(item["tokens"] for item in self._reservations)
            timing = {
                "actual_http_attempts": 1, "http_attempts": 1, "sdk_max_retries": 0,
                "request_started_at": self._wall_clock().isoformat(),
                "pacing_wait_seconds": round(wait_total, 6),
                "request_interval_wait_seconds": round(interval_wait_total, 6),
                "token_budget_wait_seconds": round(token_wait_total, 6),
                "estimated_input_token_reservation": input_reservation,
                "estimated_output_token_reservation": max(0, int(max_output_tokens)),
                "estimated_token_reservation": reserve,
                "tokens_per_minute_limit": self.tokens_per_minute,
                "recent_reserved_tokens_before_request": recent_reserved - reserve,
                "recent_reserved_tokens_after_request": recent_reserved,
                "token_usage_status": "unknown", "reported_usage_tokens": None,
                "local_budget_rejected": False,
            }
            try:
                response = operation()
            except Exception as exc:
                try:
                    setattr(exc, "mistral_request_timing", timing)
                except Exception:
                    pass
                # Without a usage report, retain the conservative reservation for 60 seconds.
                raise

            actual = self._reported_total_tokens(response)
            if actual is not None:
                reservation["tokens"] = actual
                timing["reported_usage_tokens"] = actual
                timing["token_usage_status"] = "reported"
                timing["recent_reserved_tokens_after_request"] = sum(item["tokens"] for item in self._reservations)
                timing["observed_token_budget_overrun"] = timing["recent_reserved_tokens_after_request"] > self.tokens_per_minute
            else:
                timing["observed_token_budget_overrun"] = False
                timing["token_reservation_policy"] = "conservative_estimate_retained_when_provider_usage_unknown"
            return response, timing


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return default if value is None or not value.strip() else float(value)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return default if value is None or not value.strip() else int(value)


def create_shared_limiter_from_environment() -> MistralRequestLimiter:
    return MistralRequestLimiter(
        min_interval_seconds=_env_float("MISTRAL_MIN_REQUEST_INTERVAL_SECONDS", 40.0),
        tokens_per_minute=_env_int("MISTRAL_TOKENS_PER_MINUTE", 40_000),
        request_overhead_tokens=_env_int("MISTRAL_REQUEST_TOKEN_OVERHEAD", 256),
    )

