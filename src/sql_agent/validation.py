"""Deterministic PostgreSQL read-only SQL AST validator."""

from __future__ import annotations

from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from sql_agent.models import ValidationResult

_ALLOWED_ROOT_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except)

_FORBIDDEN_NODE_NAMES = (
    "Alter",
    "Analyze",
    "Call",
    "Command",
    "Commit",
    "Copy",
    "Create",
    "Delete",
    "Drop",
    "Execute",
    "Explain",
    "Grant",
    "Insert",
    "Into",
    "Lock",
    "Merge",
    "Pragma",
    "Revoke",
    "Rollback",
    "Set",
    "Transaction",
    "TruncateTable",
    "Update",
)

_FORBIDDEN_NODE_TYPES: tuple[type[exp.Expression], ...] = tuple(
    node_type
    for name in _FORBIDDEN_NODE_NAMES
    if isinstance((node_type := getattr(exp, name, None)), type)
    and issubclass(node_type, exp.Expression)
)

_FORBIDDEN_FUNCTIONS = frozenset(
    {
        "current_setting",
        "dblink",
        "dblink_connect",
        "dblink_exec",
        "lo_export",
        "lo_import",
        "pg_cancel_backend",
        "pg_ls_dir",
        "pg_read_binary_file",
        "pg_read_file",
        "pg_reload_conf",
        "pg_rotate_logfile",
        "pg_sleep",
        "pg_stat_file",
        "pg_terminate_backend",
        "query_to_xml",
        "set_config",
    }
)


def _strip_markdown_fences(sql: str) -> str:
    text = sql.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _function_name(node: Any) -> str | None:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    if isinstance(node, exp.Func):
        sql_name = node.sql_name()
        return str(sql_name).lower() if sql_name else None
    return None


def _extract_integer_limit(statement: exp.Expression) -> int | None:
    limit_clause = statement.args.get("limit")
    if not isinstance(limit_clause, exp.Limit):
        return None
    limit_expr = limit_clause.expression
    if isinstance(limit_expr, exp.Literal) and limit_expr.is_int:
        try:
            return int(limit_expr.this)
        except ValueError:
            return None
    return None


def _enforce_row_cap(statement: exp.Expression, max_rows: int) -> exp.Expression:
    fetch_cap = max_rows + 1
    existing_limit = _extract_integer_limit(statement)
    if existing_limit is not None and 0 < existing_limit <= max_rows:
        return statement

    if isinstance(statement, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        return statement.limit(fetch_cap)
    return statement


def validate_readonly_sql(sql: str, *, max_rows: int = 100) -> ValidationResult:
    """Validate that SQL is a single read-only PostgreSQL query and enforce a safe row cap."""
    cleaned = _strip_markdown_fences(sql)
    if not cleaned:
        return ValidationResult(valid=False, error="SQL query is empty.")

    try:
        parsed = sqlglot.parse(cleaned, read="postgres")
    except ParseError as exc:
        return ValidationResult(valid=False, error=f"Failed to parse SQL: {exc}")

    statements = [stmt for stmt in parsed if stmt is not None]
    if not statements:
        return ValidationResult(valid=False, error="SQL query is empty.")
    if len(statements) > 1:
        return ValidationResult(
            valid=False,
            error="Only a single SQL statement is permitted per turn.",
        )

    statement = statements[0]
    if not isinstance(statement, _ALLOWED_ROOT_TYPES):
        return ValidationResult(
            valid=False,
            error=(
                f"Only read-only SELECT queries are allowed "
                f"(received {statement.__class__.__name__})."
            ),
        )

    for node in statement.walk():
        if isinstance(node, exp.Lock) or (
            isinstance(node, exp.Select) and bool(node.args.get("locks"))
        ):
            return ValidationResult(
                valid=False,
                error="Row-level locking clauses (FOR UPDATE / FOR SHARE) are forbidden.",
            )
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            return ValidationResult(
                valid=False,
                error=f"Forbidden SQL operation detected: {node.__class__.__name__}.",
            )
        fn_name = _function_name(node)
        if fn_name in _FORBIDDEN_FUNCTIONS:
            return ValidationResult(
                valid=False,
                error=f"Forbidden PostgreSQL function detected: {fn_name}.",
            )

    capped = _enforce_row_cap(statement.copy(), max_rows=max_rows)
    normalized_sql = capped.sql(dialect="postgres")
    return ValidationResult(valid=True, normalized_sql=normalized_sql)
