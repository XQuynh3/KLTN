"""Configure evaluator access locally without publishing a shared default key."""
from __future__ import annotations

import os
from pathlib import Path
import secrets

from dotenv import dotenv_values


def ensure_evaluator_key(env_file: Path, *, environ=None) -> str:
    environment = os.environ if environ is None else environ
    configured = environment.get("EVALUATOR_API_KEY", "")
    if configured and configured.strip():
        return configured
    values = dotenv_values(env_file, encoding="utf-8-sig") if env_file.is_file() else {}
    configured = values.get("EVALUATOR_API_KEY")
    if isinstance(configured, str) and configured.strip():
        return configured
    key = secrets.token_urlsafe(32)
    original = env_file.read_bytes() if env_file.is_file() else b""
    newline = b"\r\n" if b"\r\n" in original else b"\n"
    prefix = b"" if not original or original.endswith(b"\n") else newline
    addition = prefix + b"EVALUATOR_API_KEY=" + key.encode("ascii") + newline
    env_file.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "ab") as stream:
        if os.name != "nt":
            os.fchmod(stream.fileno(), 0o600)
        stream.write(addition)
    return key
