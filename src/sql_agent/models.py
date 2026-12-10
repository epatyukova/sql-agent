"""Core immutable data models for the terminal SQL agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None

    def to_langfuse_dict(self) -> dict[str, int]:
        details: dict[str, int] = {}
        if self.input_tokens is not None:
            details["input"] = self.input_tokens
        if self.output_tokens is not None:
            details["output"] = self.output_tokens
        return details


class ModelAction(StrEnum):
    QUERY = "query"
    CLARIFY = "clarify"
    REFUSE = "refuse"


@dataclass(frozen=True)
class ModelDecision:
    action: ModelAction
    sql: str | None = None
    question: str | None = None
    explanation: str = ""
    usage: TokenUsage | None = None
    raw_response: str | None = None


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    normalized_sql: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    row_count: int = 0
    truncated: bool = False
    duration_ms: float = 0.0
    error: str | None = None


class TurnOutcome(StrEnum):
    SUCCESS_WITH_ROWS = "success_with_rows"
    SUCCESS_EMPTY = "success_empty"
    CLARIFICATION = "clarification"
    REFUSED = "refused"
    ERROR = "error"


@dataclass(frozen=True)
class TurnResult:
    question: str
    outcome: TurnOutcome
    sql: str | None = None
    query_result: QueryResult | None = None
    explanation: str = ""
    clarification_question: str | None = None
    error: str | None = None
    repair_attempts: int = 0


@dataclass(frozen=True)
class SchemaTable:
    name: str
    columns: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ForeignKeyRelation:
    source_table: str
    source_column: str
    target_table: str
    target_column: str


@dataclass(frozen=True)
class DateRange:
    table: str
    column: str
    min_value: str | None
    max_value: str | None


@dataclass(frozen=True)
class SchemaSummary:
    tables: tuple[SchemaTable, ...] = ()
    foreign_keys: tuple[ForeignKeyRelation, ...] = ()
    date_ranges: tuple[DateRange, ...] = ()

    def to_prompt_text(self) -> str:
        lines: list[str] = ["Tables:"]
        for table in self.tables:
            cols = ", ".join(f"{col_name} ({col_type})" for col_name, col_type in table.columns)
            lines.append(f"- {table.name}: {cols}")

        if self.foreign_keys:
            lines.append("")
            lines.append("Foreign keys (join paths):")
            for fk in self.foreign_keys:
                src = f"{fk.source_table}.{fk.source_column}"
                tgt = f"{fk.target_table}.{fk.target_column}"
                lines.append(f"- {src} -> {tgt}")

        if self.date_ranges:
            lines.append("")
            lines.append("Observed timestamp ranges:")
            for dr in self.date_ranges:
                lines.append(f"- {dr.table}.{dr.column}: {dr.min_value} to {dr.max_value}")

        return "\n".join(lines)


@dataclass
class SessionState:
    session_id: str = field(default_factory=lambda: f"session-{uuid4().hex[:12]}")
    turns: list[TurnResult] = field(default_factory=list)
    schema: SchemaSummary | None = None

    def reset(self) -> None:
        self.session_id = f"session-{uuid4().hex[:12]}"
        self.turns.clear()
