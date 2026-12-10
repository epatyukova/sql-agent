"""Deterministic terminal rendering for SQL agent turn outcomes."""

from __future__ import annotations

from decimal import Decimal
from io import StringIO
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from sql_agent.models import TurnOutcome, TurnResult


def _format_cell(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, Decimal):
        return f"{value:.2f}" if value == value.quantize(Decimal("0.01")) else str(value)
    return str(value)


def render_turn_result(turn: TurnResult, console: Console) -> None:
    """Render a TurnResult to a Rich console without ever fabricating rows."""
    if turn.outcome is TurnOutcome.CLARIFICATION:
        body = turn.clarification_question or "Could you clarify your question?"
        if turn.explanation:
            body = f"{body}\n\nReason: {turn.explanation}"
        console.print(Panel(body, title="Clarification needed", border_style="yellow"))
        return

    if turn.outcome is TurnOutcome.REFUSED:
        reason = turn.explanation or turn.error or "This request cannot be executed."
        console.print(Panel(reason, title="Request refused", border_style="red"))
        return

    if turn.outcome is TurnOutcome.ERROR:
        if turn.sql:
            console.print(
                Panel(
                    Syntax(turn.sql, "sql", word_wrap=True),
                    title="Attempted SQL",
                    border_style="red",
                )
            )
        reason = turn.error or "Unknown execution error."
        console.print(
            Panel(
                f"{reason}\n\nNo rows were returned.",
                title="Query failed",
                border_style="red",
            )
        )
        return

    if turn.sql:
        console.print(
            Panel(
                Syntax(turn.sql, "sql", word_wrap=True),
                title="Executed SQL",
                border_style="cyan",
            )
        )

    if turn.outcome is TurnOutcome.SUCCESS_EMPTY or turn.query_result is None:
        console.print("[yellow]0 rows returned.[/yellow]")
        if turn.explanation:
            console.print(turn.explanation)
        return

    result = turn.query_result
    table = Table(show_header=True, header_style="bold")
    for col in result.columns:
        table.add_column(col)
    for row in result.rows:
        table.add_row(*(_format_cell(cell) for cell in row))
    console.print(table)

    row_word = "row" if result.row_count == 1 else "rows"
    summary = f"{result.row_count} {row_word} returned ({result.duration_ms:.1f} ms)."
    if result.truncated:
        summary += " Output truncated to configured row limit."
    console.print(summary)
    if turn.explanation:
        console.print(turn.explanation)


def format_turn_result(turn: TurnResult) -> str:
    """Render a TurnResult into plain text suitable for logs, evals, and tests."""
    buffer = StringIO()
    console = Console(file=buffer, force_terminal=False, color_system=None, width=100)
    render_turn_result(turn, console)
    return buffer.getvalue().strip()
