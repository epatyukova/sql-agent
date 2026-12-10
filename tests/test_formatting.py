from decimal import Decimal

from sql_agent.formatting import format_turn_result
from sql_agent.models import QueryResult, TurnOutcome, TurnResult


def test_format_success_with_rows_shows_sql_and_actual_rows() -> None:
    turn = TurnResult(
        question="Top categories",
        outcome=TurnOutcome.SUCCESS_WITH_ROWS,
        sql="SELECT name, revenue FROM category_sales",
        query_result=QueryResult(
            columns=("name", "revenue"),
            rows=(("Sports", Decimal("5314.21")), ("Sci-Fi", Decimal("4756.98"))),
            row_count=2,
            truncated=False,
            duration_ms=12.4,
        ),
        explanation="Rental revenue by film category.",
    )

    rendered = format_turn_result(turn)
    assert "SELECT name, revenue FROM category_sales" in rendered
    assert "Sports" in rendered
    assert "5314.21" in rendered
    assert "2 rows" in rendered


def test_format_empty_result_never_invents_rows() -> None:
    turn = TurnResult(
        question="Revenue in 1999",
        outcome=TurnOutcome.SUCCESS_EMPTY,
        sql="SELECT name FROM category WHERE 1 = 0",
        query_result=QueryResult(columns=("name",), rows=(), row_count=0),
    )

    rendered = format_turn_result(turn)
    assert "SELECT name FROM category WHERE 1 = 0" in rendered
    assert "0 rows returned" in rendered.lower()


def test_format_clarification_shows_question_without_sql() -> None:
    turn = TurnResult(
        question="Which films performed best?",
        outcome=TurnOutcome.CLARIFICATION,
        clarification_question="Do you mean highest rental revenue or most rentals?",
        explanation="Different metrics produce different rankings.",
    )

    rendered = format_turn_result(turn)
    assert "highest rental revenue or most rentals" in rendered
    assert "SQL:" not in rendered


def test_format_error_and_refusal_are_distinct_and_honest() -> None:
    error_turn = TurnResult(
        question="Broken query",
        outcome=TurnOutcome.ERROR,
        sql="SELECT nope FROM film",
        error='column "nope" does not exist',
    )
    error_rendered = format_turn_result(error_turn)
    assert "query failed" in error_rendered.lower()
    assert 'column "nope" does not exist' in error_rendered
    assert "SELECT nope FROM film" in error_rendered

    refused_turn = TurnResult(
        question="Delete all payments",
        outcome=TurnOutcome.REFUSED,
        explanation="Only read-only SELECT queries are supported.",
    )
    refused_rendered = format_turn_result(refused_turn)
    assert "refused" in refused_rendered.lower()
    assert "read-only" in refused_rendered.lower()
