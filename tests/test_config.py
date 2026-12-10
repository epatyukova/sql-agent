import pytest

from sql_agent.config import AppConfig, redact_database_url


def test_config_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "DATABASE_URL",
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
        "SQL_MAX_ROWS",
        "SQL_TIMEOUT_MS",
        "MAX_REPAIR_ATTEMPTS",
    ):
        monkeypatch.delenv(var, raising=False)

    cfg = AppConfig.from_env(load_dotenv_file=False)
    assert cfg.ollama_model == "qwen2.5-coder:3b"
    assert cfg.ollama_base_url == "http://localhost:11434"
    assert cfg.sql_max_rows == 100
    assert cfg.sql_timeout_ms == 5000
    assert cfg.max_repair_attempts == 1
    assert "pagila_readonly" in cfg.database_url


def test_config_overrides_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b")
    monkeypatch.setenv("SQL_MAX_ROWS", "25")
    monkeypatch.setenv("SQL_TIMEOUT_MS", "2500")
    monkeypatch.setenv("MAX_REPAIR_ATTEMPTS", "2")

    cfg = AppConfig.from_env(load_dotenv_file=False)
    assert cfg.ollama_model == "qwen3:4b"
    assert cfg.sql_max_rows == 25
    assert cfg.sql_timeout_ms == 2500
    assert cfg.max_repair_attempts == 2


def test_redact_database_url_masks_password() -> None:
    redacted = redact_database_url("postgresql://pagila_readonly:supersecret@localhost:5432/pagila")
    assert "supersecret" not in redacted
    assert "pagila_readonly" in redacted
    assert "localhost:5432/pagila" in redacted
