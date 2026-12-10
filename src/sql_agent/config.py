"""Typed application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

DEFAULT_DATABASE_URL = "postgresql://pagila_readonly:pagila_readonly@localhost:55432/pagila"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "qwen2.5-coder:3b"


def _parse_positive_int(env_name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return max(value, minimum)


def _parse_positive_float(env_name: str, default: float, *, minimum: float = 1.0) -> float:
    raw = os.getenv(env_name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return max(value, minimum)


def redact_database_url(database_url: str) -> str:
    """Return a connection string with any password replaced by '***'."""
    parsed = urlsplit(database_url)
    if parsed.password is None:
        return database_url
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port is not None else ""
    user = parsed.username or ""
    netloc = f"{user}:***@{host}{port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


@dataclass(frozen=True)
class AppConfig:
    database_url: str = DEFAULT_DATABASE_URL
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    ollama_timeout_seconds: float = 60.0
    sql_max_rows: int = 100
    sql_timeout_ms: int = 5000
    max_repair_attempts: int = 1

    @classmethod
    def from_env(cls, *, load_dotenv_file: bool = True) -> AppConfig:
        if load_dotenv_file:
            load_dotenv()

        return cls(
            database_url=os.getenv("DATABASE_URL") or DEFAULT_DATABASE_URL,
            ollama_base_url=(os.getenv("OLLAMA_BASE_URL") or DEFAULT_OLLAMA_BASE_URL).rstrip("/"),
            ollama_model=os.getenv("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL,
            ollama_timeout_seconds=_parse_positive_float("OLLAMA_TIMEOUT_SECONDS", 60.0),
            sql_max_rows=_parse_positive_int("SQL_MAX_ROWS", 100, minimum=1),
            sql_timeout_ms=_parse_positive_int("SQL_TIMEOUT_MS", 5000, minimum=100),
            max_repair_attempts=_parse_positive_int("MAX_REPAIR_ATTEMPTS", 1, minimum=0),
        )
