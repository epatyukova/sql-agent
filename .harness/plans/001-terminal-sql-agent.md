# Plan 001: Local Read-Only Terminal SQL Agent

- **Stage**: `verify`
- **Status**: Completed and verified against live Pagila PostgreSQL 18 + Ollama `qwen2.5-coder:3b`

## Goal

Deliver a local, single-user, read-only terminal SQL agent over Pagila with multi-turn follow-up support, clarification on ambiguous prompts, zero fabricated rows, optional Langfuse observability, and semantic offline evaluations.

## Non-goals

- Web UI, hosted inference, persistent cross-session chat history, and database writes.

## Affected files

- Project config & harness: `pyproject.toml`, `uv.lock`, `Makefile`, `.gitignore`, `.env.example`, `.githooks/pre-commit`, `scripts/check_secrets.py`, `README.md`
- Database setup: `docker-compose.yml`, `docker/postgres/Dockerfile`, `docker/postgres/init/01-load-pagila.sh`, `docker/postgres/init/02-create-readonly-role.sh`
- Application modules: `src/sql_agent/models.py`, `src/sql_agent/config.py`, `src/sql_agent/validation.py`, `src/sql_agent/database.py`, `src/sql_agent/schema.py`, `src/sql_agent/llm.py`, `src/sql_agent/formatting.py`, `src/sql_agent/telemetry.py`, `src/sql_agent/agent.py`, `src/sql_agent/cli.py`, `src/sql_agent/__main__.py`, `src/sql_agent/__init__.py`, `src/sql_agent/evaluation.py`
- Tests & evals: `evals/cases.json`, `tests/test_validation.py`, `tests/test_config.py`, `tests/test_database.py`, `tests/test_schema.py`, `tests/test_llm.py`, `tests/test_formatting.py`, `tests/test_telemetry.py`, `tests/test_agent.py`, `tests/test_evaluation.py`, `tests/test_acceptance.py`

## Acceptance criteria

- `"Which film categories earned the most rental revenue in 2025?"` followed by `"What about store 2?"` both produce valid read-only SQL and semantically matching Pagila database rows.
- Ambiguous prompts (e.g., `"Which films performed best?"`) ask for clarification without executing SQL or fabricating rows.
- Empty query results and failed queries remain distinct and never invent rows.
- Read-only enforcement holds at both SQL AST validation (`sqlglot`) and PostgreSQL role (`pagila_readonly` + `default_transaction_read_only = on`).
- Langfuse tracing and evaluation scoring are optional and best-effort (never fail a user query).
