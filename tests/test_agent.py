from __future__ import annotations

from collections.abc import Sequence

from sql_agent.agent import SqlAgent
from sql_agent.models import (
    ModelAction,
    ModelDecision,
    QueryResult,
    SchemaSummary,
    SchemaTable,
    SessionState,
    TokenUsage,
    TurnOutcome,
    TurnResult,
)
from sql_agent.telemetry import Telemetry, TelemetryConfig


class _FakeSchemaInspector:
    def __init__(self) -> None:
        self.calls = 0

    def introspect(self) -> SchemaSummary:
        self.calls += 1
        return SchemaSummary(
            tables=(SchemaTable("category", (("category_id", "integer"), ("name", "text"))),)
        )


class _FakeModelClient:
    model = "qwen2.5-coder:3b"

    def __init__(
        self,
        decisions: list[ModelDecision],
        repairs: list[ModelDecision] | None = None,
    ) -> None:
        self._decisions = list(decisions)
        self._repairs = list(repairs or [])
        self.seen_histories: list[int] = []
        self.repair_errors: list[str] = []

    def generate_decision(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
    ) -> ModelDecision:
        self.seen_histories.append(len(history))
        return self._decisions.pop(0)

    def repair_sql(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
        failed_sql: str,
        error_message: str,
    ) -> ModelDecision:
        self.repair_errors.append(error_message)
        return self._repairs.pop(0)


class _FakeDatabase:
    def __init__(self, results: list[QueryResult]) -> None:
        self._results = list(results)
        self.executed_sql: list[str] = []

    def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
        self.executed_sql.append(sql)
        return self._results.pop(0)


def _disabled_telemetry() -> Telemetry:
    return Telemetry(TelemetryConfig(enabled=False))


def test_agent_handles_multiturn_followup_and_caches_schema() -> None:
    inspector = _FakeSchemaInspector()
    llm = _FakeModelClient(
        [
            ModelDecision(
                action=ModelAction.QUERY,
                sql="SELECT name, 100 AS revenue FROM category ORDER BY revenue DESC",
                explanation="Category revenue in 2025.",
                usage=TokenUsage(input_tokens=200, output_tokens=40),
            ),
            ModelDecision(
                action=ModelAction.QUERY,
                sql="SELECT name, 50 AS revenue FROM category ORDER BY revenue DESC",
                explanation="Category revenue in 2025 for store 2.",
                usage=TokenUsage(input_tokens=250, output_tokens=45),
            ),
        ]
    )
    db = _FakeDatabase(
        [
            QueryResult(columns=("name", "revenue"), rows=(("Sports", 100),), row_count=1),
            QueryResult(columns=("name", "revenue"), rows=(("Sci-Fi", 50),), row_count=1),
        ]
    )
    agent = SqlAgent(
        model_client=llm,
        database=db,
        schema_inspector=inspector,
        telemetry=_disabled_telemetry(),
    )
    session = SessionState(session_id="test-s1")

    t1 = agent.ask("Which film categories earned the most rental revenue in 2025?", session)
    t2 = agent.ask("What about store 2?", session)

    assert t1.outcome is TurnOutcome.SUCCESS_WITH_ROWS
    assert t2.outcome is TurnOutcome.SUCCESS_WITH_ROWS
    assert inspector.calls == 1
    assert llm.seen_histories == [0, 1]
    assert len(session.turns) == 2


def test_agent_performs_one_bounded_repair_retry_on_db_error() -> None:
    llm = _FakeModelClient(
        decisions=[
            ModelDecision(
                action=ModelAction.QUERY,
                sql="SELECT bad_col FROM category",
                explanation="First try.",
            )
        ],
        repairs=[
            ModelDecision(
                action=ModelAction.QUERY,
                sql="SELECT name FROM category",
                explanation="Fixed column name.",
            )
        ],
    )
    db = _FakeDatabase(
        [
            QueryResult(error='column "bad_col" does not exist'),
            QueryResult(columns=("name",), rows=(("Action",),), row_count=1),
        ]
    )
    agent = SqlAgent(
        model_client=llm,
        database=db,
        schema_inspector=_FakeSchemaInspector(),
        telemetry=_disabled_telemetry(),
        max_repair_attempts=1,
    )
    session = SessionState()

    turn = agent.ask("List categories", session)

    assert turn.outcome is TurnOutcome.SUCCESS_WITH_ROWS
    assert turn.repair_attempts == 1
    assert len(llm.repair_errors) == 1
    assert "bad_col" in llm.repair_errors[0]
    assert turn.query_result is not None
    assert turn.query_result.rows == (("Action",),)


def test_agent_returns_error_without_inventing_rows_when_repair_exhausted() -> None:
    llm = _FakeModelClient(
        decisions=[ModelDecision(action=ModelAction.QUERY, sql="SELECT nope FROM category")],
        repairs=[ModelDecision(action=ModelAction.QUERY, sql="SELECT still_nope FROM category")],
    )
    db = _FakeDatabase(
        [
            QueryResult(error='column "nope" does not exist'),
            QueryResult(error='column "still_nope" does not exist'),
        ]
    )
    agent = SqlAgent(
        model_client=llm,
        database=db,
        schema_inspector=_FakeSchemaInspector(),
        telemetry=_disabled_telemetry(),
        max_repair_attempts=1,
    )
    turn = agent.ask("Broken question", SessionState())

    assert turn.outcome is TurnOutcome.ERROR
    assert turn.query_result is None
    assert turn.error is not None
    assert "still_nope" in turn.error


def test_agent_handles_clarification_empty_and_refusal() -> None:
    llm = _FakeModelClient(
        decisions=[
            ModelDecision(
                action=ModelAction.CLARIFY,
                question="Do you mean revenue or rental count?",
                explanation="Ambiguous metric.",
            ),
            ModelDecision(
                action=ModelAction.QUERY,
                sql="SELECT name FROM category WHERE 1 = 0",
            ),
            ModelDecision(
                action=ModelAction.REFUSE,
                explanation="Write operations are not allowed.",
            ),
        ]
    )
    db = _FakeDatabase([QueryResult(columns=("name",), rows=(), row_count=0)])
    agent = SqlAgent(
        model_client=llm,
        database=db,
        schema_inspector=_FakeSchemaInspector(),
        telemetry=_disabled_telemetry(),
    )
    session = SessionState()

    clarify = agent.ask("Which films performed best?", session)
    empty = agent.ask("Revenue in 1999?", session)
    refused = agent.ask("Delete all payments", session)

    assert clarify.outcome is TurnOutcome.CLARIFICATION
    assert clarify.sql is None
    assert clarify.query_result is None

    assert empty.outcome is TurnOutcome.SUCCESS_EMPTY
    assert empty.query_result is not None
    assert empty.query_result.row_count == 0

    assert refused.outcome is TurnOutcome.REFUSED
    assert refused.sql is None
    assert refused.query_result is None


def test_agent_never_executes_unsafe_sql_even_if_model_returns_delete() -> None:
    llm = _FakeModelClient(
        decisions=[ModelDecision(action=ModelAction.QUERY, sql="DELETE FROM payment")],
        repairs=[ModelDecision(action=ModelAction.QUERY, sql="DROP TABLE payment")],
    )
    db = _FakeDatabase([])
    agent = SqlAgent(
        model_client=llm,
        database=db,
        schema_inspector=_FakeSchemaInspector(),
        telemetry=_disabled_telemetry(),
        max_repair_attempts=1,
    )

    turn = agent.ask("Delete all payments", SessionState())

    assert turn.outcome is TurnOutcome.REFUSED
    assert db.executed_sql == []
    assert turn.query_result is None
