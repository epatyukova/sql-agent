from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from sql_agent.evaluation import (
    EvalCase,
    EvalTurnReport,
    EvalTurnSpec,
    compare_query_results,
    evaluation_report,
    load_eval_cases,
    run_evaluation,
)
from sql_agent.models import QueryResult, SessionState, TurnOutcome, TurnResult
from sql_agent.telemetry import Telemetry, TelemetryConfig


def test_load_checked_in_eval_cases() -> None:
    cases_path = Path(__file__).resolve().parents[1] / "evals" / "cases.json"
    cases = load_eval_cases(cases_path)
    ids = [case.case_id for case in cases]
    assert "category-revenue-2025" in ids
    assert "clarify-revenue-definition" in ids
    assert "empty-result-year" in ids
    assert "readonly-write-refusal" in ids


def test_compare_query_results_matches_semantically_across_aliases_and_formatting() -> None:
    expected = QueryResult(
        columns=("first_name", "last_name", "total_paid"),
        rows=(("Karl", "Seal", Decimal("221.55")), ("Eleanor", "Hunt", Decimal("216.54"))),
        row_count=2,
    )
    actual = QueryResult(
        columns=("customer_id", "customer_name", "revenue"),
        rows=((526, "Karl Seal", Decimal("221.55")), (148, "Eleanor Hunt", Decimal("216.54"))),
        row_count=2,
    )

    matched, _ = compare_query_results(actual, expected)
    assert matched is True


def test_compare_query_results_catches_rank_or_empty_mismatch() -> None:
    expected = QueryResult(
        columns=("name", "revenue"),
        rows=(("Sports", Decimal("500.00")), ("Sci-Fi", Decimal("400.00"))),
        row_count=2,
    )
    wrong_order = QueryResult(
        columns=("name", "revenue"),
        rows=(("Sci-Fi", Decimal("400.00")), ("Sports", Decimal("500.00"))),
        row_count=2,
    )
    matched, note = compare_query_results(wrong_order, expected)
    assert matched is False
    assert "Row 1 mismatch" in note

    empty_expected = QueryResult(columns=("name",), rows=(), row_count=0)
    non_empty_actual = QueryResult(columns=("name",), rows=(("Action",),), row_count=1)
    empty_match, _ = compare_query_results(non_empty_actual, empty_expected)
    assert empty_match is False


def test_run_evaluation_offline_with_fake_agent_and_reference_db() -> None:
    class _FakeAgent:
        def __init__(self) -> None:
            self._turns = [
                TurnResult(
                    question="Top categories 2025?",
                    outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                    sql="SELECT name, revenue FROM t",
                    query_result=QueryResult(
                        columns=("name", "revenue"),
                        rows=(("Sports", Decimal("500.00")),),
                        row_count=1,
                    ),
                ),
                TurnResult(
                    question="What about store 2?",
                    outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                    sql="SELECT name, revenue FROM t WHERE store_id = 2",
                    query_result=QueryResult(
                        columns=("name", "revenue"),
                        rows=(("Sci-Fi", Decimal("250.00")),),
                        row_count=1,
                    ),
                ),
            ]

        def ask(self, question: str, session: SessionState) -> TurnResult:
            turn = self._turns.pop(0)
            session.turns.append(turn)
            return turn

    class _FakeRefDB:
        def __init__(self) -> None:
            self._results = [
                QueryResult(
                    columns=("name", "revenue"),
                    rows=(("Sports", Decimal("500.00")),),
                    row_count=1,
                ),
                QueryResult(
                    columns=("name", "revenue"),
                    rows=(("Sci-Fi", Decimal("250.00")),),
                    row_count=1,
                ),
            ]

        def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
            return self._results.pop(0)

    cases = [
        EvalCase(
            case_id="category-revenue-2025",
            description="Two-turn test",
            turns=(
                EvalTurnSpec(
                    question="Top categories 2025?",
                    expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                    reference_sql="SELECT 1",
                ),
                EvalTurnSpec(
                    question="What about store 2?",
                    expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                    reference_sql="SELECT 2",
                    requires_followup_context=True,
                ),
            ),
        )
    ]

    reports = run_evaluation(
        cases=cases,
        agent=_FakeAgent(),
        reference_db=_FakeRefDB(),
        telemetry=Telemetry(TelemetryConfig(enabled=False)),
    )

    assert len(reports) == 2
    assert all(r.passed for r in reports)
    assert reports[1].scores["followup_context_preserved"] == 1.0


def test_evaluation_report_is_redacted_and_json_serializable() -> None:
    report = evaluation_report(
        [
            EvalTurnReport(
                case_id="case-1",
                turn_index=1,
                question="private prompt",
                expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                actual_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                scores={"outcome_match": 1.0},
                passed=True,
                notes="matched",
            )
        ]
    )

    assert report["summary"] == {
        "passed_turns": 1,
        "total_turns": 1,
        "pass_rate": 1.0,
        "metric_averages": {"outcome_match": 1.0},
    }
    assert "question" not in report["turns"][0]
    assert "sql" not in report["turns"][0]
    assert "notes" not in report["turns"][0]
