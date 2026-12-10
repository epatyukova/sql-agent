"""Read-only PostgreSQL query executor with transaction and timeout guardrails."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import psycopg

from sql_agent.config import redact_database_url
from sql_agent.models import QueryResult


def _sanitize_error(message: str, database_url: str) -> str:
    parsed = urlsplit(database_url)
    cleaned = message
    if parsed.password:
        cleaned = cleaned.replace(parsed.password, "***")
    return cleaned.strip()


class ReadOnlyDatabase:
    """Execute queries strictly inside read-only PostgreSQL transactions."""

    def __init__(
        self,
        database_url: str,
        *,
        timeout_ms: int = 5000,
        max_rows: int = 100,
        connect_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.database_url = database_url
        self.timeout_ms = timeout_ms
        self.max_rows = max_rows
        self._connect_fn: Callable[..., Any] = connect_fn or psycopg.connect

    @property
    def redacted_dsn(self) -> str:
        return redact_database_url(self.database_url)

    def ping(self) -> tuple[bool, str | None]:
        result = self.execute_readonly("SELECT 1 AS ok", max_rows=1)
        if result.error is not None:
            return False, result.error
        return True, None

    def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
        effective_max = self.max_rows if max_rows is None else max_rows
        start = time.perf_counter()
        try:
            with (
                self._connect_fn(self.database_url, connect_timeout=5) as conn,
                conn.cursor() as cur,
            ):
                cur.execute("SET LOCAL TRANSACTION READ ONLY")
                cur.execute(f"SET LOCAL statement_timeout = {int(self.timeout_ms)}")
                cur.execute(sql)

                if cur.description is None:
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                    return QueryResult(duration_ms=elapsed_ms)

                columns = tuple(str(col.name) for col in cur.description)
                fetched = cur.fetchmany(effective_max + 1)
                truncated = len(fetched) > effective_max
                rows = tuple(tuple(row) for row in fetched[:effective_max])
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                return QueryResult(
                    columns=columns,
                    rows=rows,
                    row_count=len(rows),
                    truncated=truncated,
                    duration_ms=elapsed_ms,
                )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return QueryResult(
                duration_ms=elapsed_ms,
                error=_sanitize_error(str(exc), self.database_url),
            )
