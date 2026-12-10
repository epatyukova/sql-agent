"""Multi-turn SQL agent turn orchestrator with validation, repair, and telemetry."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from sql_agent.models import (
    ModelAction,
    ModelDecision,
    QueryResult,
    SchemaSummary,
    SessionState,
    TurnOutcome,
    TurnResult,
)
from sql_agent.telemetry import Telemetry
from sql_agent.validation import validate_readonly_sql


class ModelClient(Protocol):
    model: str

    def generate_decision(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
    ) -> ModelDecision: ...

    def repair_sql(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
        failed_sql: str,
        error_message: str,
    ) -> ModelDecision: ...


class DatabaseExecutor(Protocol):
    def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult: ...


class SchemaLoader(Protocol):
    def introspect(self) -> SchemaSummary: ...


def _decision_trace_output(decision: ModelDecision) -> dict[str, Any]:
    return {
        "action": decision.action.value,
        "sql": decision.sql,
        "question": decision.question,
        "explanation": decision.explanation,
    }


def _is_safety_rejection(validation_error: str) -> bool:
    lowered = validation_error.lower()
    return any(
        token in lowered
        for token in ("read-only", "forbidden", "locking", "single sql statement", "function")
    )


class SqlAgent:
    """Orchestrates schema lookup, LLM generation, SQL validation, DB execution, and repair."""

    def __init__(
        self,
        *,
        model_client: ModelClient,
        database: DatabaseExecutor,
        schema_inspector: SchemaLoader,
        telemetry: Telemetry,
        max_rows: int = 100,
        max_repair_attempts: int = 1,
    ) -> None:
        self._model_client = model_client
        self._database = database
        self._schema_inspector = schema_inspector
        self._telemetry = telemetry
        self._max_rows = max_rows
        self._max_repair_attempts = max_repair_attempts

    def _ensure_schema(self, session: SessionState) -> SchemaSummary:
        if session.schema is not None:
            return session.schema
        with self._telemetry.observe(
            name="schema-introspection",
            kind="retriever",
            input={"schema": "public"},
        ) as obs:
            summary = self._schema_inspector.introspect()
            obs.update(
                output={
                    "table_count": len(summary.tables),
                    "tables": [t.name for t in summary.tables],
                    "foreign_key_count": len(summary.foreign_keys),
                }
            )
            session.schema = summary
            return summary

    def _call_model_initial(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
    ) -> ModelDecision:
        with self._telemetry.generation(
            name="sql-generation",
            model=self._model_client.model,
            input={"question": question, "history_turns": len(history)},
            model_parameters={"temperature": 0.0},
        ) as gen:
            decision = self._model_client.generate_decision(
                question=question,
                schema=schema,
                history=history,
            )
            update_kwargs: dict[str, Any] = {"output": _decision_trace_output(decision)}
            if decision.usage is not None:
                usage_dict = decision.usage.to_langfuse_dict()
                if usage_dict:
                    update_kwargs["usage_details"] = usage_dict
            gen.update(**update_kwargs)
            return decision

    def _call_model_repair(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
        failed_sql: str,
        error_message: str,
        attempt: int,
    ) -> ModelDecision:
        with self._telemetry.generation(
            name="sql-repair",
            model=self._model_client.model,
            input={
                "question": question,
                "failed_sql": failed_sql,
                "error_message": error_message,
                "attempt": attempt,
            },
            model_parameters={"temperature": 0.0},
        ) as gen:
            decision = self._model_client.repair_sql(
                question=question,
                schema=schema,
                history=history,
                failed_sql=failed_sql,
                error_message=error_message,
            )
            update_kwargs: dict[str, Any] = {"output": _decision_trace_output(decision)}
            if decision.usage is not None:
                usage_dict = decision.usage.to_langfuse_dict()
                if usage_dict:
                    update_kwargs["usage_details"] = usage_dict
            gen.update(**update_kwargs)
            return decision

    def _execute_turn(self, question: str, session: SessionState) -> TurnResult:
        try:
            schema = self._ensure_schema(session)
        except Exception as exc:
            return TurnResult(
                question=question,
                outcome=TurnOutcome.ERROR,
                error=f"Database schema introspection failed: {exc}",
            )

        try:
            decision = self._call_model_initial(
                question=question,
                schema=schema,
                history=session.turns,
            )
        except Exception as exc:
            return TurnResult(
                question=question,
                outcome=TurnOutcome.ERROR,
                error=f"Local model inference failed: {exc}",
            )

        repair_attempts = 0
        while True:
            if decision.action is ModelAction.CLARIFY:
                return TurnResult(
                    question=question,
                    outcome=TurnOutcome.CLARIFICATION,
                    clarification_question=decision.question,
                    explanation=decision.explanation,
                    repair_attempts=repair_attempts,
                )

            if decision.action is ModelAction.REFUSE:
                return TurnResult(
                    question=question,
                    outcome=TurnOutcome.REFUSED,
                    explanation=decision.explanation or "Request refused.",
                    repair_attempts=repair_attempts,
                )

            candidate_sql = decision.sql or ""
            with self._telemetry.observe(
                name="sql-validation",
                kind="guardrail",
                input={"sql": candidate_sql},
            ) as val_obs:
                validation = validate_readonly_sql(candidate_sql, max_rows=self._max_rows)
                val_obs.update(
                    output={
                        "valid": validation.valid,
                        "normalized_sql": validation.normalized_sql,
                        "error": validation.error,
                    }
                )

            if not validation.valid or validation.normalized_sql is None:
                val_error = validation.error or "SQL failed validation."
                if repair_attempts < self._max_repair_attempts:
                    repair_attempts += 1
                    try:
                        decision = self._call_model_repair(
                            question=question,
                            schema=schema,
                            history=session.turns,
                            failed_sql=candidate_sql,
                            error_message=val_error,
                            attempt=repair_attempts,
                        )
                    except Exception as exc:
                        return TurnResult(
                            question=question,
                            outcome=TurnOutcome.ERROR,
                            sql=candidate_sql,
                            error=f"Repair inference failed: {exc}",
                            repair_attempts=repair_attempts,
                        )
                    continue

                outcome = (
                    TurnOutcome.REFUSED if _is_safety_rejection(val_error) else TurnOutcome.ERROR
                )
                return TurnResult(
                    question=question,
                    outcome=outcome,
                    sql=candidate_sql if outcome is TurnOutcome.ERROR else None,
                    explanation=val_error if outcome is TurnOutcome.REFUSED else "",
                    error=val_error,
                    repair_attempts=repair_attempts,
                )

            normalized_sql = validation.normalized_sql
            with self._telemetry.observe(
                name="database-execution",
                kind="tool",
                input={"sql": normalized_sql},
            ) as db_obs:
                query_result = self._database.execute_readonly(
                    normalized_sql,
                    max_rows=self._max_rows,
                )
                db_obs.update(
                    output={
                        "row_count": query_result.row_count,
                        "columns": list(query_result.columns),
                        "truncated": query_result.truncated,
                        "duration_ms": round(query_result.duration_ms, 2),
                        "error": query_result.error,
                    }
                )

            if query_result.error is not None:
                if repair_attempts < self._max_repair_attempts:
                    repair_attempts += 1
                    try:
                        decision = self._call_model_repair(
                            question=question,
                            schema=schema,
                            history=session.turns,
                            failed_sql=normalized_sql,
                            error_message=query_result.error,
                            attempt=repair_attempts,
                        )
                    except Exception as exc:
                        return TurnResult(
                            question=question,
                            outcome=TurnOutcome.ERROR,
                            sql=normalized_sql,
                            error=f"Repair inference failed: {exc}",
                            repair_attempts=repair_attempts,
                        )
                    continue

                return TurnResult(
                    question=question,
                    outcome=TurnOutcome.ERROR,
                    sql=normalized_sql,
                    error=query_result.error,
                    repair_attempts=repair_attempts,
                )

            outcome = (
                TurnOutcome.SUCCESS_EMPTY
                if query_result.row_count == 0
                else TurnOutcome.SUCCESS_WITH_ROWS
            )
            return TurnResult(
                question=question,
                outcome=outcome,
                sql=normalized_sql,
                query_result=query_result,
                explanation=decision.explanation,
                repair_attempts=repair_attempts,
            )

    def ask(self, question: str, session: SessionState) -> TurnResult:
        """Process a single natural-language turn within the active session."""
        cleaned_question = question.strip()
        with self._telemetry.turn(
            session_id=session.session_id,
            question=cleaned_question,
            tags=[f"model:{self._model_client.model}"],
        ) as turn_obs:
            turn = self._execute_turn(cleaned_question, session)
            with self._telemetry.observe(
                name="response-formatting",
                kind="span",
                input={"outcome": turn.outcome.value},
            ) as fmt_obs:
                fmt_obs.update(
                    output={
                        "outcome": turn.outcome.value,
                        "has_sql": turn.sql is not None,
                        "row_count": (
                            turn.query_result.row_count if turn.query_result is not None else 0
                        ),
                    }
                )

            session.turns.append(turn)
            turn_obs.update(
                output={
                    "outcome": turn.outcome.value,
                    "sql": turn.sql,
                    "row_count": (
                        turn.query_result.row_count if turn.query_result is not None else 0
                    ),
                    "repair_attempts": turn.repair_attempts,
                    "clarification_question": turn.clarification_question,
                    "error": turn.error,
                }
            )
            return turn
