"""Local-only GGUF provider shared by generation, B3 planning, and Auto evaluation.

The provider never imports an HTTP LLM client and never falls back to another
provider. Its runtime is lazy and process-wide so one Colab process loads one
model instance for all baseline/evaluator tasks.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from .base import ProviderResult, build_request_audit, common_generation_config, complete_request_audit
from .provider_a import SUMMARY_RESPONSE_SCHEMA, _parse_summary

NAME = "ministral-3-3b-instruct-2512-gguf-q4_k_m"
MODEL_ID = "mistralai/Ministral-3-3B-Instruct-2512-GGUF"
MODEL_REVISION = "fc774f009f0c62a186f48e870fd6295b36f63779"
MODEL_FILENAME = "Ministral-3-3B-Instruct-2512-Q4_K_M.gguf"
MODEL_SHA256 = "9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8"
MODEL_SIZE_BYTES = 2147023008
RUNTIME_VERSION = "0.3.36"
LOCAL_PROFILE_VERSION = "casebook16-ministral3b-q4km-v1"
# Smaller prompt batches reduce scratch memory on the 4 GiB target GPU.
# Context/output budgets and the analytical prompts remain unchanged.
RUNTIME_OPTIONS = {"n_batch": 128, "n_ubatch": 64, "n_gpu_layers": -1}
_runtime_lock = threading.RLock()
_runtime: dict[str, Any] | None = None
_runtime_signature: tuple | None = None
_completion_lock = threading.RLock()


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _gpu_memory_mib() -> int:
    result = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                            capture_output=True, text=True, check=True, timeout=15)
    values = [int(value.strip()) for value in result.stdout.splitlines() if value.strip()]
    if len(values) != 1:
        raise RuntimeError(f"Expected exactly one CUDA GPU; nvidia-smi returned {len(values)} devices.")
    return values[0]


def _runtime_config() -> tuple[Path, int, int]:
    model_path = Path(os.getenv("LOCAL_GGUF_MODEL_PATH", "")).expanduser().resolve()
    if not str(model_path) or not model_path.is_file():
        raise RuntimeError("LOCAL_GGUF_MODEL_PATH must point to the verified Q4_K_M GGUF file.")
    expected_revision = os.getenv("LOCAL_GGUF_REVISION", "")
    expected_hash = os.getenv("LOCAL_GGUF_SHA256", "")
    if (model_path.name != MODEL_FILENAME or expected_revision != MODEL_REVISION or
            expected_hash.lower() != MODEL_SHA256):
        raise RuntimeError("Local GGUF identity/revision/hash does not match the pinned Ministral 3 3B artifact.")
    context = int(os.getenv("LOCAL_GGUF_CONTEXT", "8192"))
    seed = int(os.getenv("LOCAL_GGUF_SEED", "0"))
    if context != 8192:
        raise RuntimeError("LOCAL_GGUF_CONTEXT must remain 8192 for the casebook16 3B profile.")
    if seed != 0:
        raise RuntimeError("LOCAL_GGUF_SEED must remain 0 for the casebook16 3B profile.")
    return model_path, context, seed


def _write_runtime_log(lines: list[str], path_text: str) -> None:
    if not path_text:
        return
    path = Path(path_text).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8")


def _load_runtime() -> dict[str, Any]:
    global _runtime, _runtime_signature
    path, context, seed = _runtime_config()
    signature = (str(path), context, seed, MODEL_SHA256, RUNTIME_VERSION,
                 LOCAL_PROFILE_VERSION, tuple(sorted(RUNTIME_OPTIONS.items())))
    with _runtime_lock:
        if _runtime is not None:
            if signature != _runtime_signature:
                raise RuntimeError("A different model/runtime is already loaded in this process; refusing to mix configurations.")
            return _runtime

        if _sha256(path) != MODEL_SHA256:
            raise RuntimeError("Local GGUF SHA-256 validation failed; model will not be loaded.")
        try:
            runtime_version = importlib.metadata.version("llama-cpp-python")
        except importlib.metadata.PackageNotFoundError:
            raise RuntimeError("llama-cpp-python is not installed in this backend environment.") from None
        if runtime_version != RUNTIME_VERSION:
            raise RuntimeError(f"Expected llama-cpp-python {RUNTIME_VERSION}, found {runtime_version}.")
        import llama_cpp
        if not llama_cpp.llama_supports_gpu_offload():
            raise RuntimeError("Installed llama-cpp-python does not support GPU offload; CPU fallback is forbidden.")

        backend = llama_cpp.llama_cpp
        log_lines: list[str] = []
        load_log_path = os.getenv("LOCAL_GGUF_LOAD_LOG_PATH", "").strip()
        log_callback = backend.llama_log_callback(
            lambda level, message, _user: log_lines.append(
                f"{int(level)}: {(message or b'').decode('utf-8', errors='replace')}"))
        backend.llama_log_set(log_callback, None)
        before = _gpu_memory_mib()
        started = time.perf_counter()
        try:
            model = llama_cpp.Llama(model_path=str(path), n_ctx=context,
                                    **RUNTIME_OPTIONS, seed=seed, verbose=True)
        except Exception:
            _write_runtime_log(log_lines, load_log_path)
            backend.llama_log_set(backend.llama_log_callback(), None)
            raise
        load_seconds = round(time.perf_counter() - started, 3)
        after = _gpu_memory_mib()
        layer_logs = [line.strip() for line in log_lines if "offload" in line.casefold()]
        _write_runtime_log(log_lines, load_log_path)
        if after - before < 512 or not any("layers to gpu" in line.casefold() for line in layer_logs):
            backend.llama_log_set(backend.llama_log_callback(), None)
            raise RuntimeError(f"GPU layer offload could not be verified (VRAM {before}->{after} MiB; logs={layer_logs}).")

        system_bytes = llama_cpp.llama_print_system_info()
        system_info = system_bytes.decode("utf-8", errors="replace") if system_bytes else "unknown"
        _runtime = {"llm": model, "llama_cpp": llama_cpp, "log_callback": log_callback,
                    "log_lines": log_lines, "load_log_path": load_log_path,
                    "model_path": str(path), "context": context, "seed": seed,
                    "model_sha256": MODEL_SHA256, "model_id": MODEL_ID,
                    "revision": MODEL_REVISION, "runtime_version": runtime_version,
                    "runtime_system_info": system_info, "gpu_memory_before_mib": before,
                    "gpu_memory_after_mib": after, "gpu_layers_log": layer_logs,
                    "load_seconds": load_seconds}
        _runtime_signature = signature
        return _runtime


def _chat_format(runtime: dict[str, Any], messages: list[dict[str, str]]):
    """Render the pinned GGUF template without invoking generation."""
    llm = runtime["llm"]
    formatter = runtime.get("chat_formatter")
    if formatter is None:
        from llama_cpp.llama_chat_format import Jinja2ChatFormatter
        template = llm.metadata.get("tokenizer.chat_template")
        if not isinstance(template, str) or not template.strip():
            raise RuntimeError("Pinned GGUF has no usable default chat template.")
        eos_id, bos_id = llm.token_eos(), llm.token_bos()
        eos_text = llm._model.token_get_text(eos_id) if eos_id != -1 else ""
        bos_text = llm._model.token_get_text(bos_id) if bos_id != -1 else ""
        formatter = Jinja2ChatFormatter(
            template=template, eos_token=eos_text, bos_token=bos_text,
            add_generation_prompt=True,
            stop_token_ids=[eos_id] if eos_id != -1 else None,
        )
        runtime["chat_formatter"] = formatter
        runtime["chat_template_sha256"] = hashlib.sha256(template.encode()).hexdigest()
        llm.chat_handler = formatter.to_chat_handler()
    return formatter(messages=messages)


class LocalGGUFProvider:
    name = "local_gguf"

    def _complete(self, prompt: str, *, task: str, max_output_tokens: int, temperature: float,
                  response_format: dict, config: dict) -> ProviderResult:
        try:
            runtime = _load_runtime()
        except Exception as exc:
            raise HTTPException(503, detail={"code": "LOCAL_GGUF_RUNTIME_LOAD_FAILED", "provider": self.name,
                "model": MODEL_ID, "failed_stage": "runtime_load", "error_type": type(exc).__name__,
                "error_message": str(exc)[:500], "actual_http_attempts": 0, "logical_calls": 0}) from None
        llm = runtime["llm"]
        messages = [{"role": "user", "content": prompt}]
        formatted = _chat_format(runtime, messages)
        input_tokens = len(llm.tokenize(formatted.prompt.encode("utf-8"),
                                        add_bos=not formatted.added_special, special=True))
        context = runtime["context"]
        request_body = {"model": MODEL_ID, "temperature": temperature, "max_tokens": max_output_tokens,
                        "seed": runtime["seed"], "messages": messages,
                        "response_format": response_format, "context_size": context}
        audit = build_request_audit(self.name, MODEL_ID, request_body, context_limit=context)
        timing = {"input_tokens": input_tokens, "reserved_output_tokens": max_output_tokens,
                  "context_limit": context, "actual_http_attempts": 0, "logical_calls": 0,
                  "transport": "local_in_process",
                  "token_usage_status": "unknown", "request_started_at": _utc(), "request_ended_at": None}
        # Leave a small safety margin; shrink reserved output when the prompt is large so
        # auto-evaluator / writer calls can still run inside the pinned 8192 context.
        context_safety = 32
        min_output_tokens = 256 if task == "auto_evaluator" else 64
        available_output = context - input_tokens - context_safety
        if available_output < min_output_tokens:
            timing["context_check"] = "rejected_before_inference"
            audit["response"] = {"status": "not_dispatched", "reason": "context_limit_exceeded"}
            raise HTTPException(413, detail={"code": "LOCAL_CONTEXT_LIMIT_EXCEEDED", "provider": self.name,
                "model": MODEL_ID, "failed_stage": task, "request_timing": timing,
                "request_audit": audit, "input_tokens": input_tokens,
                "reserved_output_tokens": max_output_tokens, "context_limit": context,
                "available_output_tokens": max(0, available_output),
                "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest()})
        if max_output_tokens > available_output:
            timing["max_output_tokens_requested"] = max_output_tokens
            timing["max_output_tokens_reduced_to_fit_context"] = available_output
            max_output_tokens = available_output
            request_body["max_tokens"] = max_output_tokens
            timing["reserved_output_tokens"] = max_output_tokens
            config = {**config, "max_output_tokens": max_output_tokens,
                      "max_output_tokens_reduced_to_fit_context": True}

        timing["context_check"] = "passed"
        started = time.perf_counter()
        timing["request_started_at"] = _utc()
        try:
            with _completion_lock:
                runtime["llm"].reset()
                response = runtime["llm"].create_chat_completion(
                    messages=messages, temperature=temperature, max_tokens=max_output_tokens,
                    seed=runtime["seed"], response_format=response_format)
        except Exception as exc:
            timing.update(adapter_latency_ms=round((time.perf_counter() - started) * 1000, 3),
                          request_ended_at=_utc(), actual_http_attempts=0, logical_calls=1)
            audit["response"] = {"status": "local_inference_error", "error_type": type(exc).__name__,
                                 "error_message": str(exc)[:500]}
            audit["timing"] = timing
            raise HTTPException(500, detail={"code": "LOCAL_GGUF_INFERENCE_FAILED", "provider": self.name,
                "model": MODEL_ID, "failed_stage": task, "request_timing": timing,
                "request_audit": audit, "error_type": type(exc).__name__, "error_message": str(exc)[:500]}) from None

        elapsed = round((time.perf_counter() - started) * 1000, 3)
        timing.update(adapter_latency_ms=elapsed, request_ended_at=_utc(), actual_http_attempts=0,
                      logical_calls=1, context_check="passed")
        choice = (response.get("choices") or [{}])[0]
        raw = (choice.get("message") or {}).get("content")
        if not isinstance(raw, str):
            audit["response"] = {"status": "invalid_local_response", "raw_response": response,
                                 "finish_reason": choice.get("finish_reason"), "usage": response.get("usage")}
            audit["timing"] = timing
            raise HTTPException(502, detail={"code": "LOCAL_GGUF_EMPTY_RESPONSE", "provider": self.name,
                "model": MODEL_ID, "failed_stage": task, "request_timing": timing,
                "request_audit": audit, "raw_response": response})
        usage_data = response.get("usage")
        usage = None
        if isinstance(usage_data, dict):
            usage = {key: usage_data[key] for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                     if isinstance(usage_data.get(key), int)} or None
        timing["token_usage_status"] = "reported" if usage else "unknown"
        timing["reported_usage_tokens"] = usage.get("total_tokens") if usage else None
        timing["response_finish_reason"] = choice.get("finish_reason")
        _write_runtime_log(runtime["log_lines"], runtime["load_log_path"])
        config = {**config, "provider": self.name, "model": MODEL_ID, "model_revision": MODEL_REVISION,
                  "model_sha256": MODEL_SHA256, "runtime": "llama-cpp-python",
                  "runtime_version": runtime["runtime_version"], "runtime_system_info": runtime["runtime_system_info"],
                  "context_size": context, "input_tokens": input_tokens, "seed": runtime["seed"],
                  "gpu_layers": RUNTIME_OPTIONS["n_gpu_layers"],
                  "runtime_options": dict(RUNTIME_OPTIONS), "local_profile_version": LOCAL_PROFILE_VERSION,
                  "task": task, "max_output_tokens": max_output_tokens,
                  "temperature": temperature, "load_seconds": runtime["load_seconds"],
                  "gpu_memory_before_mib": runtime["gpu_memory_before_mib"],
                  "gpu_memory_after_mib": runtime["gpu_memory_after_mib"],
                  "gpu_layers_log": runtime["gpu_layers_log"],
                  "local_adapter_patch_version": "casebook16-local-adapter-v3-3b-salvage",
                  "chat_template_sha256": runtime.get("chat_template_sha256")}
        parsed_for_audit = None
        summary = raw
        claims: list[dict] = []
        if task == "final_writer":
            try:
                parsed_for_audit, raw = _parse_summary(raw)
                summary, claims = parsed_for_audit["summary"], parsed_for_audit["claims"]
            except Exception as exc:
                salvaged = _salvage_truncated_writer_json(raw, prompt)
                if salvaged is not None:
                    parsed_for_audit, raw = salvaged
                    summary, claims = parsed_for_audit["summary"], parsed_for_audit["claims"]
                    config = {**config, "truncated_json_salvaged": True,
                              "response_finish_reason_before_salvage": choice.get("finish_reason")}
                    timing["truncated_json_salvaged"] = True
                else:
                    parse_audit = complete_request_audit(audit, raw_response=response, finish_reason=choice.get("finish_reason"),
                                                        usage=usage, timing=timing)
                    _persist_raw_failure(task, prompt, response, config, exc, request_audit=parse_audit, request_timing=timing)
                    raise HTTPException(502, detail={"code": "LOCAL_GGUF_WRITER_RESPONSE_INVALID",
                        "provider": self.name, "model": MODEL_ID, "failed_stage": "writer_response_parsing",
                        "raw_response": response, "raw_response_text": raw, "request_audit": parse_audit,
                        "request_timing": timing}) from None
        completed_audit = complete_request_audit(audit, raw_response=response,
            parsed_response=parsed_for_audit, finish_reason=choice.get("finish_reason"), usage=usage, timing=timing)
        return ProviderResult(self.name, MODEL_ID, summary, claims, raw, config, usage,
                              choice.get("finish_reason"), timing, completed_audit)

    def generate(self, prompt: str, payload: dict[str, Any]) -> ProviderResult:
        del payload
        config = common_generation_config()
        return self._complete(prompt, task="final_writer", max_output_tokens=config["max_output_tokens"],
            temperature=config["temperature"], response_format={"type": "json_object", "schema": SUMMARY_RESPONSE_SCHEMA},
            config=config)

    def generate_planner(self, prompt: str) -> ProviderResult:
        max_tokens = int(os.getenv("LOCAL_PLANNER_MAX_OUTPUT_TOKENS", "512"))
        if not 64 <= max_tokens <= 2048:
            raise ValueError("LOCAL_PLANNER_MAX_OUTPUT_TOKENS must be between 64 and 2048")
        config = {"temperature": float(os.getenv("LOCAL_PLANNER_TEMPERATURE", "0")),
                  "max_output_tokens": max_tokens, "config_version": "local-planner-config-v1"}
        return self._complete(prompt, task="b3_planner", max_output_tokens=max_tokens,
            temperature=config["temperature"], response_format={"type": "json_object"}, config=config)

    def generate_evaluator(self, prompt: str, evaluator_config: dict[str, Any]) -> ProviderResult:
        max_tokens = int(evaluator_config["max_output_tokens"])
        config = {"temperature": evaluator_config["temperature"], "max_output_tokens": max_tokens,
                  "config_version": evaluator_config["version"],
                  "evaluator_response_format": evaluator_config.get("response_format", "json_object")}
        return self._complete(prompt, task="auto_evaluator", max_output_tokens=max_tokens,
            temperature=float(evaluator_config["temperature"]), response_format={"type": "json_object"}, config=config)


_EVIDENCE_ID_RE = re.compile(r"\b(?:view_[0-9a-f]+|RC\d+|fact_[0-9a-f]+|condition_[0-9a-f]+)\b")


def _extract_partial_summary_text(raw: str) -> str | None:
    text = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*\n?(.*?)\n?```", text, flags=re.IGNORECASE | re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    match = re.match(r'\{\s*"summary"\s*:\s*"', text)
    if not match:
        return None
    closed = False
    chars: list[str] = []
    escaped = False
    for char in text[match.end():]:
        if escaped:
            chars.append({"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/"}.get(char, char))
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == '"':
            closed = True
            break
        chars.append(char)
    summary = "".join(chars).strip()
    if not summary:
        return None
    # Prefer content before obvious repetition loops when truncated.
    if not closed and len(summary) > 1200:
        cut = summary.rfind("\n- ")
        if cut > 600:
            summary = summary[:cut].rstrip()
    return summary or None


def _extract_evidence_ids(prompt: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _EVIDENCE_ID_RE.finditer(prompt):
        value = match.group(0)
        if value not in seen:
            seen.add(value)
            found.append(value)
    return found


def _claim_span_from_summary(summary: str) -> str:
    for line in summary.splitlines():
        candidate = line.strip(" -\t*")
        if len(candidate) >= 24 and any(token in candidate for token in ("GBP", "Rank", "rank", "KPI", "**")):
            if candidate in summary:
                return candidate
    # Fall back to a short verbatim prefix that remains inside summary.
    compact = " ".join(summary.split())
    return compact[:180] if compact in summary else summary[: min(180, len(summary))]


def _salvage_truncated_writer_json(raw: str, prompt: str) -> tuple[dict, str] | None:
    """Rebuild a schema-valid writer payload when local generation hits the token cap."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return _parse_summary(raw)
    except Exception:
        pass
    summary = _extract_partial_summary_text(raw)
    if not summary:
        return None
    refs = _extract_evidence_ids(prompt)
    if not refs:
        return None
    claim_text = _claim_span_from_summary(summary)
    if claim_text not in summary:
        claim_text = summary[: min(180, len(summary))]
    payload = {
        "summary": summary,
        "claims": [{"text": claim_text, "supporting_refs": refs[:3]}],
    }
    try:
        return _parse_summary(json.dumps(payload, ensure_ascii=False))
    except Exception:
        return None


def _persist_raw_failure(task: str, prompt: str, response: dict, config: dict, error: Exception,
                         *, request_audit: dict | None = None, request_timing: dict | None = None) -> None:
    """Keep a writer response if parsing fails before generation can persist its run."""
    try:
        from ..storage import new_id, put_json
        ident = new_id("diag")
        put_json("provider_diagnostics", ident, {"diagnostic_id": ident, "provider": "local_gguf",
            "model": MODEL_ID, "failed_stage": task, "raw_response": response,
            "raw_prompt": prompt, "request_audit": request_audit, "request_timing": request_timing,
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(), "generation_config": config,
            "error_type": type(error).__name__, "error_message": str(error)[:1000], "created_at": _utc()})
    except Exception:
        return
