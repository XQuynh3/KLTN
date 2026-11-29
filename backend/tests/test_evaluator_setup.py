"""Exercise first-start evaluator setup without model calls or real credentials."""
import importlib.util
import os
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi import HTTPException

from app.evaluator_setup import ensure_evaluator_key


@pytest.mark.parametrize("original", [b"", b"EVALUATOR_API_KEY=\n", b"EVALUATOR_API_KEY=   \n", b"DATA_DIR=./store", b"DATA_DIR=./store\r\nEVALUATOR_API_KEY=\r\n"])
def test_missing_or_blank_key_gets_persisted_without_changing_other_configuration(tmp_path, original):
    env = tmp_path / ".env"
    env.write_bytes(original)
    key = ensure_evaluator_key(env, environ={})
    assert len(key) >= 40
    assert dotenv_values(env)["EVALUATOR_API_KEY"] == key
    assert env.read_bytes().startswith(original)
    saved = env.read_bytes()
    assert ensure_evaluator_key(env, environ={"EVALUATOR_API_KEY": ""}) == key
    assert env.read_bytes() == saved
    if os.name != "nt":
        assert env.stat().st_mode & 0o777 == 0o600


def test_key_is_unique_per_host_and_is_not_a_shared_default(tmp_path):
    first = ensure_evaluator_key(tmp_path / "first" / ".env", environ={})
    second = ensure_evaluator_key(tmp_path / "second" / ".env", environ={})
    assert first != second


def test_existing_file_key_and_unrelated_settings_are_preserved(tmp_path):
    env = tmp_path / ".env"
    original = b'DATA_DIR=./existing-store\nEVALUATOR_API_KEY="fixture-evaluator-access"\nMISTRAL_API_KEY=unrelated-fixture\n'
    env.write_bytes(original)
    assert ensure_evaluator_key(env, environ={}) == "fixture-evaluator-access"
    assert env.read_bytes() == original


def test_process_key_has_precedence_and_is_not_written_to_disk(tmp_path):
    env = tmp_path / ".env"
    env.write_text("EVALUATOR_API_KEY=fixture-file-access\n")
    original = env.read_bytes()
    assert ensure_evaluator_key(env, environ={"EVALUATOR_API_KEY": "fixture-process-access"}) == "fixture-process-access"
    assert env.read_bytes() == original


def test_new_key_keeps_evaluator_routes_protected(tmp_path, monkeypatch):
    from app.v2.api import evaluator_access
    key = ensure_evaluator_key(tmp_path / ".env", environ={})
    monkeypatch.setenv("EVALUATOR_API_KEY", key)
    evaluator_access(key)
    for supplied in (None, "wrong-fixture-access"):
        with pytest.raises(HTTPException) as error:
            evaluator_access(supplied)
        assert error.value.status_code == 403
        assert error.value.detail == {"code": "EVALUATOR_ACCESS_REQUIRED"}


def test_missing_configuration_error_remains_explicit(monkeypatch):
    from app.v2.api import evaluator_access
    monkeypatch.delenv("EVALUATOR_API_KEY", raising=False)
    with pytest.raises(HTTPException) as error:
        evaluator_access(None)
    assert error.value.status_code == 503
    assert error.value.detail == {"code": "EVALUATOR_NOT_CONFIGURED"}


def test_workspace_recovers_from_not_configured_and_still_requires_the_generated_key(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app, load_backend_environment
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("EVALUATOR_API_KEY", "")
    client = TestClient(app)
    route = "/api/evaluations/graded/workspace/cases?annotator_id=fixture-reviewer"
    missing = client.get(route)
    assert missing.status_code == 503
    assert missing.json()["detail"]["code"] == "EVALUATOR_NOT_CONFIGURED"
    env = tmp_path / ".env"
    key = ensure_evaluator_key(env, environ={})
    load_backend_environment(env)
    denied = client.get(route)
    assert denied.status_code == 403
    allowed = client.get(route, headers={"X-Evaluator-Key": key})
    assert allowed.status_code == 200
    assert allowed.json()["cases"] == []


def test_existing_dotenv_key_fills_an_empty_inherited_variable(tmp_path, monkeypatch):
    from app.main import load_backend_environment
    env = tmp_path / ".env"
    env.write_text("EVALUATOR_API_KEY=fixture-configured-access\n")
    monkeypatch.setenv("EVALUATOR_API_KEY", "")
    load_backend_environment(env)
    assert os.environ["EVALUATOR_API_KEY"] == "fixture-configured-access"


def test_existing_process_key_is_not_replaced_by_dotenv(tmp_path, monkeypatch):
    from app.main import load_backend_environment
    env = tmp_path / ".env"
    env.write_text("EVALUATOR_API_KEY=fixture-file-access\n")
    monkeypatch.setenv("EVALUATOR_API_KEY", "fixture-process-access")
    load_backend_environment(env)
    assert os.environ["EVALUATOR_API_KEY"] == "fixture-process-access"


def test_setup_cli_shows_only_the_evaluator_key_when_explicitly_requested(tmp_path, monkeypatch, capsys):
    script = Path(__file__).parents[2] / "colab" / "configure_evaluator.py"
    spec = importlib.util.spec_from_file_location("evaluator_setup_cli_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = tmp_path / ".env"
    env.write_text("EVALUATOR_API_KEY=fixture-evaluator-access\nMISTRAL_API_KEY=unrelated-provider-fixture\n")
    monkeypatch.delenv("EVALUATOR_API_KEY", raising=False)
    assert module.main(["--env-file", str(env)]) == 0
    default_output = capsys.readouterr().out
    assert "fixture-evaluator-access" not in default_output
    assert module.main(["--env-file", str(env), "--show"]) == 0
    output = capsys.readouterr().out
    assert "fixture-evaluator-access" in output
    assert "unrelated-provider-fixture" not in output
