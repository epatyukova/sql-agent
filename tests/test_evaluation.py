from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

from rich.console import Console

from sql_agent.evaluation import (
    EvalCase,
    EvalTurnReport,
    EvalTurnSpec,
    _print_report,
    compare_query_results,
    evaluation_report,
    load_eval_cases,
    load_validated_evaluation_report,
    main,
    publish_evaluation_report,
    run_evaluation,
    write_evaluation_report,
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


def test_evaluation_report_averages_sparse_metrics_over_scored_turns_only() -> None:
    report = evaluation_report(
        [
            EvalTurnReport(
                case_id="case-1",
                turn_index=1,
                question="Top categories?",
                expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                actual_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                scores={
                    "outcome_match": 1.0,
                    "result_semantics_match": 1.0,
                },
                passed=True,
            ),
            EvalTurnReport(
                case_id="case-1",
                turn_index=2,
                question="What about store 2?",
                expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                actual_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                scores={
                    "outcome_match": 1.0,
                    "result_semantics_match": 1.0,
                    "followup_context_preserved": 1.0,
                },
                passed=True,
            ),
            EvalTurnReport(
                case_id="case-2",
                turn_index=1,
                question="Which films performed best?",
                expected_outcome=TurnOutcome.CLARIFICATION,
                actual_outcome=TurnOutcome.CLARIFICATION,
                scores={"outcome_match": 1.0},
                passed=True,
            ),
        ]
    )

    assert report["summary"] == {
        "passed_turns": 3,
        "total_turns": 3,
        "pass_rate": 1.0,
        "metric_averages": {
            "followup_context_preserved": 1.0,
            "outcome_match": 1.0,
            "result_semantics_match": 1.0,
        },
    }


def test_evaluation_report_handles_empty_reports() -> None:
    assert evaluation_report([]) == {
        "summary": {
            "passed_turns": 0,
            "total_turns": 0,
            "pass_rate": 0.0,
            "metric_averages": {},
        },
        "turns": [],
    }


def test_write_evaluation_report_creates_parent_and_writes_redacted_json(tmp_path: Path) -> None:
    report_path = tmp_path / "nested" / "evaluation-live.json"
    write_evaluation_report(
        report_path,
        [
            EvalTurnReport(
                case_id="case-1",
                turn_index=1,
                question="secret question",
                expected_outcome=TurnOutcome.SUCCESS_EMPTY,
                actual_outcome=TurnOutcome.SUCCESS_EMPTY,
                scores={"outcome_match": 1.0},
                passed=True,
                notes="Row 1 mismatch: ('Sensitive', 42)",
            )
        ],
    )

    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["summary"]["passed_turns"] == 1
    assert "secret question" not in report_path.read_text(encoding="utf-8")
    assert "Sensitive" not in report_path.read_text(encoding="utf-8")


def test_run_evaluation_telemetry_omits_row_level_notes() -> None:
    class _FakeObservation:
        def __init__(self, record: dict[str, Any]) -> None:
            self._record = record

        def update(self, **kwargs: Any) -> None:
            self._record.setdefault("updates", []).append(kwargs)

    class _FakeLangfuseClient:
        def __init__(self) -> None:
            self.observations: list[dict[str, Any]] = []
            self.scores: list[dict[str, Any]] = []

        @contextmanager
        def start_as_current_observation(self, **kwargs: Any) -> Iterator[_FakeObservation]:
            record = dict(kwargs)
            self.observations.append(record)
            yield _FakeObservation(record)

        def score_current_trace(self, **kwargs: Any) -> None:
            self.scores.append(kwargs)

        def create_dataset(self, **_: Any) -> None:
            return

        def create_dataset_item(self, **_: Any) -> None:
            return

        def flush(self) -> None:
            return

    class _MismatchAgent:
        def ask(self, question: str, session: SessionState) -> TurnResult:
            return TurnResult(
                question=question,
                outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                sql="SELECT name, revenue FROM t",
                query_result=QueryResult(
                    columns=("name", "revenue"),
                    rows=(("ActualSecretRow", Decimal("1.00")),),
                    row_count=1,
                ),
            )

    class _MismatchRefDB:
        def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
            return QueryResult(
                columns=("name", "revenue"),
                rows=(("ExpectedSecretRow", Decimal("2.00")),),
                row_count=1,
            )

    fake_client = _FakeLangfuseClient()
    telemetry = Telemetry(TelemetryConfig(enabled=True), client=fake_client)
    cases = [
        EvalCase(
            case_id="mismatch-case",
            description="Mismatch test",
            turns=(
                EvalTurnSpec(
                    question="Top categories?",
                    expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                    reference_sql="SELECT 1",
                ),
            ),
        )
    ]

    reports = run_evaluation(
        cases=cases,
        agent=_MismatchAgent(),
        reference_db=_MismatchRefDB(),
        telemetry=telemetry,
    )

    assert len(reports) == 1
    assert reports[0].passed is False
    assert "ActualSecretRow" in reports[0].notes
    # Telemetry must not receive row-level diagnostic notes.
    update_output = fake_client.observations[0]["updates"][0]["output"]
    assert "notes" not in update_output
    assert "ActualSecretRow" not in json.dumps(fake_client.observations)
    assert all(score.get("comment") is None for score in fake_client.scores)


def test_print_report_can_redact_notes_for_shared_ci_logs() -> None:
    reports = [
        EvalTurnReport(
            case_id="case-1",
            turn_index=1,
            question="Top customers?",
            expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
            actual_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
            scores={"outcome_match": 0.0},
            passed=False,
            notes="row mismatch: MARY SMITH",
        )
    ]
    shown = Console(record=True, width=200)
    _print_report(reports, shown)
    hidden = Console(record=True, width=200)
    _print_report(reports, hidden, redact_notes=True)

    hidden_text = hidden.export_text()
    assert "MARY SMITH" in shown.export_text()
    assert "MARY SMITH" not in hidden_text
    assert "(redacted)" in hidden_text


def _valid_report() -> dict[str, Any]:
    return evaluation_report(
        [
            EvalTurnReport(
                case_id="case-1",
                turn_index=1,
                question="private prompt",
                expected_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                actual_outcome=TurnOutcome.SUCCESS_WITH_ROWS,
                scores={"outcome_match": 1.0, "sql_valid_readonly": 1.0},
                passed=True,
                notes="matched",
            )
        ]
    )


def test_load_validated_evaluation_report_accepts_redacted_artifact(tmp_path: Path) -> None:
    path = tmp_path / "evaluation-live.json"
    path.write_text(json.dumps(_valid_report()), encoding="utf-8")
    loaded = load_validated_evaluation_report(path)
    assert loaded["summary"]["passed_turns"] == 1
    assert loaded["turns"][0]["case_id"] == "case-1"
    assert "question" not in loaded["turns"][0]


def test_load_validated_evaluation_report_rejects_producer_controlled_fields(
    tmp_path: Path,
) -> None:
    path = tmp_path / "evaluation-live.json"
    tainted = _valid_report()
    tainted["turns"][0]["sql"] = "DROP TABLE payment"
    tainted["turns"][0]["question"] = "secret question"
    path.write_text(json.dumps(tainted), encoding="utf-8")
    try:
        load_validated_evaluation_report(path)
    except ValueError as exc:
        assert "unexpected" in str(exc).lower() or "disallowed" in str(exc).lower()
    else:
        raise AssertionError("tainted report must be rejected")


def test_publish_evaluation_report_sends_only_allowlisted_fields() -> None:
    class _FakeObservation:
        def update(self, **kwargs: Any) -> None:
            return

    class _FakeLangfuseClient:
        def __init__(self) -> None:
            self.observations: list[dict[str, Any]] = []
            self.scores: list[dict[str, Any]] = []

        @contextmanager
        def start_as_current_observation(self, **kwargs: Any) -> Iterator[_FakeObservation]:
            self.observations.append(dict(kwargs))
            yield _FakeObservation()

        def score_current_trace(self, **kwargs: Any) -> None:
            self.scores.append(kwargs)

        def flush(self) -> None:
            return

    fake_client = _FakeLangfuseClient()
    telemetry = Telemetry(TelemetryConfig(enabled=True), client=fake_client)
    publish_evaluation_report(_valid_report(), telemetry)

    payload = json.dumps({"observations": fake_client.observations, "scores": fake_client.scores})
    assert "private prompt" not in payload
    assert "matched" not in payload
    assert fake_client.observations[0]["input"]["case_id"] == "case-1"
    assert {score["name"] for score in fake_client.scores} == {
        "outcome_match",
        "sql_valid_readonly",
    }


def test_publish_report_cli_does_not_start_live_runtime(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    path = tmp_path / "evaluation-live.json"
    path.write_text(json.dumps(_valid_report()), encoding="utf-8")

    def _boom() -> None:
        raise AssertionError("publish mode must not start the live runtime")

    monkeypatch.setattr("sql_agent.evaluation.build_runtime", _boom)
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setattr(
        "sys.argv",
        ["sql_agent.evaluation", "--publish-report", str(path)],
    )
    assert main() == 0


def test_publish_report_cli_fails_when_configured_publish_errors(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    path = tmp_path / "evaluation-live.json"
    path.write_text(json.dumps(_valid_report()), encoding="utf-8")

    class _BrokenClient:
        @contextmanager
        def start_as_current_observation(self, **kwargs: Any) -> Iterator[Any]:
            raise RuntimeError("langfuse outage")

        def score_current_trace(self, **kwargs: Any) -> None:
            raise RuntimeError("langfuse outage")

        def flush(self) -> None:
            raise RuntimeError("langfuse outage")

    telemetry = Telemetry(TelemetryConfig(enabled=True), client=_BrokenClient())
    monkeypatch.setattr("sql_agent.evaluation.build_runtime", lambda: None)
    monkeypatch.setattr("sql_agent.evaluation.create_telemetry", lambda: telemetry)
    monkeypatch.setattr(
        "sys.argv",
        ["sql_agent.evaluation", "--publish-report", str(path)],
    )
    assert main() == 1


def test_publish_evaluation_report_fails_when_score_or_flush_fails() -> None:
    class _FakeObservation:
        def update(self, **kwargs: Any) -> None:
            return

    class _ScoreFailClient:
        @contextmanager
        def start_as_current_observation(self, **kwargs: Any) -> Iterator[_FakeObservation]:
            yield _FakeObservation()

        def score_current_trace(self, **kwargs: Any) -> None:
            raise RuntimeError("score failed")

        def flush(self) -> None:
            return

    class _FlushFailClient:
        @contextmanager
        def start_as_current_observation(self, **kwargs: Any) -> Iterator[_FakeObservation]:
            yield _FakeObservation()

        def score_current_trace(self, **kwargs: Any) -> None:
            return

        def flush(self) -> None:
            raise RuntimeError("flush failed")

    assert (
        publish_evaluation_report(
            _valid_report(), Telemetry(TelemetryConfig(enabled=True), client=_ScoreFailClient())
        )
        is False
    )
    assert (
        publish_evaluation_report(
            _valid_report(), Telemetry(TelemetryConfig(enabled=True), client=_FlushFailClient())
        )
        is False
    )


def test_acceptance_workflow_keeps_langfuse_secrets_off_the_live_runner() -> None:
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "acceptance.yml"
    ).read_text(encoding="utf-8")
    live_job, _, publish_job = workflow.partition("publish-scores:")
    assert "LANGFUSE_PUBLIC_KEY" not in live_job
    assert "LANGFUSE_SECRET_KEY" not in live_job
    assert "LANGFUSE_BASE_URL" not in live_job
    assert "curl -fsSL https://ollama.com/install.sh" not in workflow
    assert "publish-scores:" in workflow
    assert "needs: live-stack" in publish_job
    assert "LANGFUSE_SECRET_KEY" in publish_job
    assert "make publish-evaluate" in publish_job
    assert "github.ref == 'refs/heads/main'" in publish_job
    assert "ref: main" in publish_job
    assert "report_ready" in live_job
    assert "report_ready == 'true'" in publish_job
    makefile = (Path(__file__).resolve().parents[1] / "Makefile").read_text(encoding="utf-8")
    assert "--publish-report" in makefile
    assert "make evaluate" not in publish_job
    assert "make db-up" not in publish_job
    assert "ollama" not in publish_job.lower()
