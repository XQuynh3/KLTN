import os

from app.main import load_backend_environment


def test_local_groq_key_fills_empty_process_variable(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=local-test-key\n", encoding="utf-8")
    monkeypatch.setenv("GROQ_API_KEY", "")

    load_backend_environment(env_file)

    assert os.environ["GROQ_API_KEY"] == "local-test-key"


def test_nonempty_process_groq_key_takes_precedence(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=local-test-key\n", encoding="utf-8")
    monkeypatch.setenv("GROQ_API_KEY", "deployment-test-key")

    load_backend_environment(env_file)

    assert os.environ["GROQ_API_KEY"] == "deployment-test-key"
