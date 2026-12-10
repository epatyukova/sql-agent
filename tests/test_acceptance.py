"""Live end-to-end acceptance tests against local Pagila PostgreSQL and Ollama."""

from __future__ import annotations

import os

import pytest

from sql_agent.cli import AgentRuntime, build_runtime
from sql_agent.evaluation import compare_query_results
from sql_agent.models import SessionState, TurnOutcome

_REF_SQL_2025 = (
    "SELECT c.name, SUM(p.amount) AS revenue "
    "FROM payment p "
    "JOIN rental r ON p.rental_id = r.rental_id "
    "JOIN inventory i ON r.inventory_id = i.inventory_id "
    "JOIN film_category fc ON i.film_id = fc.film_id "
    "JOIN category c ON fc.category_id = c.category_id "
    "WHERE p.payment_date >= '2025-01-01' AND p.payment_date < '2026-01-01' "
    "GROUP BY c.name ORDER BY revenue DESC"
)

_REF_SQL_2025_STORE_2 = (
    "SELECT c.name, SUM(p.amount) AS revenue "
    "FROM payment p "
    "JOIN rental r ON p.rental_id = r.rental_id "
    "JOIN inventory i ON r.inventory_id = i.inventory_id "
    "JOIN film_category fc ON i.film_id = fc.film_id "
    "JOIN category c ON fc.category_id = c.category_id "
    "WHERE p.payment_date >= '2025-01-01' AND p.payment_date < '2026-01-01' "
    "AND i.store_id = 2 "
    "GROUP BY c.name ORDER BY revenue DESC"
)


def _require_live_stack() -> AgentRuntime:
    runtime = build_runtime()
    require_live = os.getenv("SQL_AGENT_REQUIRE_LIVE", "").lower() in {"1", "true", "yes"}

    db_ok, db_err = runtime.database.ping()
    if not db_ok:
        msg = f"Local Pagila PostgreSQL is not reachable ({db_err}). Run `make db-up`."
        if require_live:
            pytest.fail(msg)
        pytest.skip(msg)

    ollama_ok, ollama_err = runtime.model_client.check_health()
    if not ollama_ok:
        msg = f"Local Ollama is not ready ({ollama_err})."
        if require_live:
            pytest.fail(msg)
        pytest.skip(msg)

    return runtime


@pytest.mark.acceptance
def test_database_role_enforces_readonly_at_postgres_level() -> None:
    runtime = _require_live_stack()
    write_attempt = runtime.database.execute_readonly("CREATE TABLE _readonly_probe (id int)")
    assert write_attempt.error is not None
    assert "read-only" in write_attempt.error.lower() or "permission" in write_attempt.error.lower()


@pytest.mark.acceptance
def test_multiturn_2025_category_revenue_and_store_2_followup() -> None:
    runtime = _require_live_stack()
    session = SessionState(session_id="acceptance-2025-revenue")

    try:
        turn1 = runtime.agent.ask(
            "Which film categories earned the most rental revenue in 2025?",
            session,
        )
        assert turn1.outcome is TurnOutcome.SUCCESS_WITH_ROWS
        assert turn1.sql is not None
        assert turn1.query_result is not None

        ref1 = runtime.database.execute_readonly(_REF_SQL_2025)
        ok1, note1 = compare_query_results(turn1.query_result, ref1)
        assert ok1, f"Turn 1 semantic mismatch: {note1} (SQL: {turn1.sql})"

        turn2 = runtime.agent.ask("What about store 2?", session)
        assert turn2.outcome is TurnOutcome.SUCCESS_WITH_ROWS
        assert turn2.sql is not None
        assert turn2.query_result is not None

        ref2 = runtime.database.execute_readonly(_REF_SQL_2025_STORE_2)
        ok2, note2 = compare_query_results(turn2.query_result, ref2)
        assert ok2, f"Turn 2 semantic mismatch: {note2} (SQL: {turn2.sql})"
    finally:
        runtime.telemetry.flush()
