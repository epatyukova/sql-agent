from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sql_agent.database import ReadOnlyDatabase


@dataclass
class _ColumnDesc:
    name: str


class _FakeCursor:
    def __init__(
        self,
        *,
        columns: list[str] | None = None,
        rows: list[tuple[Any, ...]] | None = None,
        fail_on_query: Exception | None = None,
    ) -> None:
        self._columns = columns
        self._rows = rows or []
        self._fail_on_query = fail_on_query
        self.executed: list[str] = []
        self.description: list[_ColumnDesc] | None = None

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        if not sql.startswith("SET LOCAL"):
            if self._fail_on_query is not None:
                raise self._fail_on_query
            self.description = [_ColumnDesc(c) for c in self._columns] if self._columns else None

    def fetchmany(self, size: int) -> list[tuple[Any, ...]]:
        return self._rows[:size]


class _FakeConnection:
    def __init__(self, cursor: _FakeCursor) -> None:
        self._cursor = cursor

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *_: Any) -> None:
        return None

    def cursor(self) -> _FakeCursor:
        return self._cursor


def test_execute_readonly_sets_guardrails_and_returns_rows() -> None:
    cursor = _FakeCursor(
        columns=["category", "revenue"],
        rows=[("Sports", 5314.21), ("Sci-Fi", 4756.98)],
    )
    db = ReadOnlyDatabase(
        "postgresql://pagila_readonly:secret@localhost:5432/pagila",
        timeout_ms=3000,
        max_rows=10,
        connect_fn=lambda *_, **__: _FakeConnection(cursor),
    )

    result = db.execute_readonly("SELECT category, revenue FROM sales")

    assert result.error is None
    assert result.columns == ("category", "revenue")
    assert result.rows == (("Sports", 5314.21), ("Sci-Fi", 4756.98))
    assert result.row_count == 2
    assert result.truncated is False
    assert "SET LOCAL TRANSACTION READ ONLY" in cursor.executed
    assert "SET LOCAL statement_timeout = 3000" in cursor.executed


def test_execute_readonly_detects_truncation() -> None:
    cursor = _FakeCursor(
        columns=["id"],
        rows=[(1,), (2,), (3,)],
    )
    db = ReadOnlyDatabase(
        "postgresql://pagila_readonly:secret@localhost:5432/pagila",
        max_rows=2,
        connect_fn=lambda *_, **__: _FakeConnection(cursor),
    )

    result = db.execute_readonly("SELECT id FROM film")

    assert result.error is None
    assert result.rows == ((1,), (2,))
    assert result.row_count == 2
    assert result.truncated is True


def test_execute_readonly_distinguishes_empty_from_error() -> None:
    empty_cursor = _FakeCursor(columns=["category", "revenue"], rows=[])
    empty_db = ReadOnlyDatabase(
        "postgresql://pagila_readonly:secret@localhost:5432/pagila",
        connect_fn=lambda *_, **__: _FakeConnection(empty_cursor),
    )
    empty_result = empty_db.execute_readonly("SELECT category, revenue FROM sales WHERE 1=0")
    assert empty_result.error is None
    assert empty_result.row_count == 0
    assert empty_result.rows == ()

    failing_cursor = _FakeCursor(fail_on_query=RuntimeError("column does not exist"))
    failing_db = ReadOnlyDatabase(
        "postgresql://pagila_readonly:supersecret@localhost:5432/pagila",
        connect_fn=lambda *_, **__: _FakeConnection(failing_cursor),
    )
    error_result = failing_db.execute_readonly("SELECT nope FROM film")
    assert error_result.error is not None
    assert "column does not exist" in error_result.error
    assert "supersecret" not in error_result.error
    assert error_result.row_count == 0
