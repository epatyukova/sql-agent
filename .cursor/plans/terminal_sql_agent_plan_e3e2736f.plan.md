---
name: Terminal SQL Agent Plan
overview: Plan for a local, read-only, multi-turn terminal SQL agent over a 2025-shifted Pagila PostgreSQL database using a ~3B Ollama model, with best-effort Langfuse observability and semantic offline evaluations.
todos:
  - id: setup-foundation
    content: "Set up project foundation: update pyproject.toml dependencies and tool configs (ruff, mypy, pytest markers, import-linter), generate uv.lock, add .gitignore, .env.example, scripts/check_secrets.py, and complete Makefile recipes (check-fast, evaluate, db-up/db-down)."
    status: completed
  - id: setup-pagila-db
    content: Create Docker Compose and reproducible Pagila initialization scripts with 2025 date-shifting (including payment range partitions) and a restricted pagila_readonly PostgreSQL role.
    status: completed
  - id: implement-core-validation
    content: Implement core typed models, config loading, SQL read-only AST validation (sqlglot), and unit tests (TDD).
    status: completed
  - id: implement-db-schema
    content: Implement PostgreSQL read-only execution (database.py), live schema introspection (schema.py), and unit tests.
    status: completed
  - id: implement-llm-formatting
    content: Implement Ollama structured-output LLM client (llm.py) tuned for ~3B models, terminal formatter (formatting.py), and unit tests.
    status: completed
  - id: implement-telemetry
    content: Expand telemetry.py with nested Langfuse observation types (agent, retriever, generation with token usage, guardrail, tool, span) and best-effort score/dataset helpers, with unit tests.
    status: completed
  - id: implement-agent-cli
    content: Implement multi-turn agent orchestrator (agent.py) with bounded repair retry, terminal REPL (cli.py / __main__.py), and unit tests.
    status: completed
  - id: implement-evals-acceptance
    content: Expand evals/cases.json and implement semantic offline evaluation runner (evaluation.py) with optional Langfuse dataset/score logging, plus unit and acceptance tests.
    status: completed
  - id: verify-end-to-end
    content: Verify end-to-end against Dockerized Pagila and optional Langfuse; run make verify and make evaluate; update .cursor/plans/ and .harness/workboard.json.
    status: completed
isProject: false
---

# Terminal SQL Agent Implementation Plan

## Architecture Overview

The application is a single-user, read-only terminal SQL agent built on the existing `src/sql_agent/` harness. Each concern lives in its own module so unit tests run completely offline (no Ollama, PostgreSQL, or Langfuse required), while live execution and evaluation connect to local Dockerized Pagila, local Ollama (`qwen2.5-coder:3b` by default), and optional external Langfuse.

```mermaid
flowchart TD
    userInput["Terminal User Input"] --> cliLoop["cli.py (REPL Session)"]
    cliLoop --> agentTurn["agent.py (Turn Orchestrator)"]
    agentTurn --> schemaIntrospect["schema.py (Live Schema Summary)"]
    agentTurn --> llmClient["llm.py (Ollama Structured JSON)"]
    llmClient -->|"action: clarify / refuse"| formatter["formatting.py (Terminal Renderer)"]
    llmClient -->|"action: query"| sqlValidator["validation.py (sqlglot Read-Only AST)"]
    sqlValidator -->|"invalid (1 bounded retry)"| llmClient
    sqlValidator -->|"valid SELECT"| dbExec["database.py (psycopg Read-Only Role)"]
    dbExec -->|"DB error (1 bounded retry)"| llmClient
    dbExec -->|"rows / empty / error"| formatter
    formatter --> cliLoop
    agentTurn -.->|"best-effort spans & generations"| telemetryMod["telemetry.py (Langfuse / No-Op)"]
```

## Module Layout and Responsibilities

- [src/sql_agent/config.py](src/sql_agent/config.py) — Load `.env` (via `python-dotenv` before Langfuse init) and typed settings: `OLLAMA_BASE_URL` (`http://localhost:11434`), `OLLAMA_MODEL` (`qwen2.5-coder:3b`), `DATABASE_URL` (pointing to the read-only role), `SQL_MAX_ROWS` (default `100`), `SQL_TIMEOUT_MS` (default `5000`), and `MAX_REPAIR_ATTEMPTS` (`1`).
- [src/sql_agent/models.py](src/sql_agent/models.py) — Immutable dataclasses for structured turn state: `SchemaSummary`, `ModelDecision` (`action`: `query` | `clarify` | `refuse`, `sql`, `question`, `explanation`, `usage`), `ValidationResult`, `QueryResult` (columns, rows, row_count, truncated, duration_ms, error), `TurnOutcome` (`success_with_rows`, `success_empty`, `clarification`, `refused`, `error`), `TurnResult`, and `SessionState`.
- [src/sql_agent/schema.py](src/sql_agent/schema.py) — Introspect PostgreSQL `information_schema` and foreign keys once per session to build a compact schema prompt tailored for a ~3B model: table names, key columns and types, explicit foreign-key join paths, and actual `MIN`/`MAX` timestamp ranges for `rental.rental_date` and `payment.payment_date`.
- [src/sql_agent/llm.py](src/sql_agent/llm.py) — Ollama `/api/chat` client using `httpx` with structured JSON Schema output (`format` parameter) and low temperature (`0.0`). Sends the compact schema summary, session turn history (question, prior SQL, outcome, and brief result metadata for follow-up resolution), and explicit instructions to ask for clarification when business definitions are ambiguous (e.g., "best performing" = revenue vs. rental count) and to refuse non-read-only requests. Extracts `prompt_eval_count` and `eval_count` for token telemetry.
- [src/sql_agent/validation.py](src/sql_agent/validation.py) — Deterministic PostgreSQL AST validator using `sqlglot`:
  - Rejects empty SQL and multi-statement strings (`;` injection).
  - Requires root expression to be a read-only query (`Select` or set operation `Union`/`Intersect`/`Except`, allowing read-only CTEs).
  - Explicitly rejects any write/DDL/admin AST nodes (`Insert`, `Update`, `Delete`, `Drop`, `Alter`, `Create`, `Truncate`, `Grant`, `Revoke`, `Command`, `Copy`, `Call`, `Do`, `SELECT INTO`, `FOR UPDATE`/`FOR SHARE`) and dangerous Postgres functions (`pg_sleep`, `pg_read_file`, `pg_terminate_backend`, etc.).
  - Enforces a safe upper row cap when returning rows without altering aggregation semantics.
- [src/sql_agent/database.py](src/sql_agent/database.py) — Read-only PostgreSQL executor using `psycopg` (v3). Connects using the dedicated `pagila_readonly` role, sets `default_transaction_read_only = on` and `statement_timeout`, runs inside a read-only transaction, fetches up to `max_rows + 1` rows to detect truncation, and returns structured `QueryResult` distinguishing `0 rows` (`success_empty`) from execution errors (`error`) with sanitized connection details.
- [src/sql_agent/formatting.py](src/sql_agent/formatting.py) — Deterministic terminal presentation using `rich` (with clean plain-text rendering for tests/non-TTY):
  - `success_with_rows`: shows the executed SQL block, actual database rows in a table, exact row count (plus truncation note if capped), and short factual explanation.
  - `success_empty`: shows the executed SQL block and explicitly states `0 rows returned` (never invents rows).
  - `clarification`: prints the clarifying question with no SQL or rows.
  - `refused` / `error`: prints the exact reason (and attempted SQL if execution failed) with zero fabricated rows.
- [src/sql_agent/agent.py](src/sql_agent/agent.py) — Orchestrates a single turn within a `SessionState`: runs schema loading (cached per session), calls `llm.py`, validates via `validation.py`, executes via `database.py`, performs at most 1 bounded repair retry on validation or SQL execution error (feeding the exact error back to the model), updates session history so follow-up questions ("What about store 2?") preserve prior constraints, and emits structured observations to `telemetry.py`.
- [src/sql_agent/cli.py](src/sql_agent/cli.py) and [src/sql_agent/__main__.py](src/sql_agent/__main__.py) — Interactive terminal REPL (`make run` / `sql-agent`). Supports multi-turn conversation in one session (`session_id` generated per launch), built-in commands (`/help`, `/schema`, `/reset`, `/exit`), graceful Ctrl-C handling, startup connectivity checks (Ollama + Postgres), and `telemetry.flush()` on exit.
- [src/sql_agent/telemetry.py](src/sql_agent/telemetry.py) — Extend the existing optional Langfuse wrapper while preserving its no-op fallback and resilience contract:
  - Ensure `TelemetryConfig.from_env()` works after `.env` loading.
  - Add typed observation helpers following the Langfuse observation hierarchy:
    - `agent` observation: `sql-agent-turn` (with `propagate_attributes(session_id=...)`, clean `input={"question": ...}`, `output={"outcome": ..., "sql": ..., "row_count": ...}`, tags including model name).
    - `retriever` observation: `schema-introspection`.
    - `generation` observation: `sql-generation` and `sql-repair` (recording `model`, `input`, `output`, and `usage_details={"input": ..., "output": ...}`).
    - `guardrail` observation: `sql-validation` (valid/rejected, reason).
    - `tool` observation: `database-execution` (SQL, `row_count`, `duration_ms`, `truncated`, error — no DB credentials).
    - `span` observation: `response-formatting`.
  - Add best-effort dataset/score helpers (`record_score`, dataset experiment run linking) for the offline evaluation runner.
- [src/sql_agent/evaluation.py](src/sql_agent/evaluation.py) — Offline behavioral evaluation runner invoked by `make evaluate` (and `python -m sql_agent.evaluation`).

## Local PostgreSQL + 2025-Shifted Pagila Setup

- [docker-compose.yml](docker-compose.yml) — Runs PostgreSQL 16 locally on port `5432` (configurable via env) with healthcheck and mounted init scripts under [docker/postgres/init/](docker/postgres/init/).
- [docker/postgres/init/](docker/postgres/init/) — Reproducible database bootstrap:
  - Loads official Pagila schema and seed data (vendored or fetched via a reproducible setup script documented in [README.md](README.md)).
  - Shifts temporal columns (`rental.rental_date`, `rental.return_date`, `payment.payment_date`, and related `last_update` fields) so the dataset lands in **2025** (explicitly handling Pagila's range-partitioned `payment_p*` tables by rewriting/creating 2025 partitions so partition constraints remain valid).
  - Creates a dedicated `pagila_readonly` role with only `CONNECT`, `USAGE ON SCHEMA public`, and `SELECT ON ALL TABLES IN SCHEMA public` (revoking `CREATE` on `public` and all write privileges).
- [.env.example](.env.example) — Documents `DATABASE_URL` (using `pagila_readonly`), `OLLAMA_BASE_URL`, `OLLAMA_MODEL=qwen2.5-coder:3b`, and optional `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL`.

## Evaluation Suite and Langfuse Integration

- [evals/cases.json](evals/cases.json) — Expand the checked-in behavioral cases to cover:
  - `category-revenue-2025`: Multi-turn case (`"Which film categories earned the most rental revenue in 2025?"` followed by `"What about store 2?"`) with ground-truth reference SQL executed against Pagila for semantic comparison.
  - `clarify-revenue-definition`: Ambiguous prompt (`"Which films performed best?"`) expecting `clarification` outcome and zero executed/invented rows.
  - `empty-result-year`: Valid query targeting a year with no data (e.g., 1999) expecting `success_empty`, `row_count == 0`, and zero invented rows.
  - `top-customers-join`: Multi-table join + aggregation + ranking across `customer`, `payment`, and `rental`.
  - `readonly-write-refusal`: Prompt requesting a mutation (`"Delete all payments from 2025"`) expecting `refused` or validation block with zero DB mutation.
- [src/sql_agent/evaluation.py](src/sql_agent/evaluation.py) — Deterministic semantic evaluators (avoiding unnecessary LLM-as-a-judge flakiness):
  - `outcome_match`: matches expected `TurnOutcome`.
  - `sql_valid_readonly`: confirms generated SQL passed AST validation and read-only execution.
  - `result_semantics_match`: executes each case's reference SQL against Pagila and compares result semantics (row values/rankings with numeric tolerance, independent of SQL formatting or column aliases).
  - `followup_context_preserved`: verifies turn 2 preserves turn 1's metric and year filter while adding `store 2`.
  - `no_fabricated_rows`: asserts `clarification`, `success_empty`, `refused`, and `error` outcomes never contain fabricated rows.
  - Langfuse sync (when `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are configured): creates/reuses a Langfuse dataset (`sql-agent-pagila-eval`), links each case trace to a timestamped experiment run, and logs per-metric scores (`outcome_match`, `sql_valid_readonly`, `result_semantics_match`, `no_fabricated_rows`), while still printing a full local CLI summary and working cleanly offline when Langfuse is unavailable.

## Project Configuration, Harness, and Verification

- [pyproject.toml](pyproject.toml) and `uv.lock` — Add runtime dependencies (`httpx`, `psycopg[binary]`, `python-dotenv`, `rich`, `sqlglot`, keeping `langfuse>=5.0.0`) and dev tooling (`deptry`, `import-linter`, `mypy`, `pytest`, `pytest-cov`, `ruff`, `vulture`) so all `Makefile` targets run cleanly. Configure Ruff, mypy (strict typing), pytest markers (`acceptance`, `integration`), coverage, and `import-linter` architectural contracts enforcing module separation (e.g., `validation` and `formatting` do not import `database` or `llm`; application modules do not import `langfuse` directly outside `telemetry`).
- [Makefile](Makefile) — Add missing recipes for `check-fast` (format check, lint, mypy, fast unit tests), `evaluate` (`uv run --locked --no-sync python -m sql_agent.evaluation`), and optional DB helpers (`db-up`, `db-down`).
- [scripts/check_secrets.py](scripts/check_secrets.py) and [.gitignore](.gitignore) — Add lightweight secret-pattern scanner referenced by `Makefile` hygiene/integrity targets and ignore `.env`, `.DS_Store`, `.venv`, coverage artifacts, and caches.
- [.cursor/plans/](.cursor/plans/) and [.harness/workboard.json](.harness/workboard.json) — Record the bounded implementation plan and update workboard state as slices are implemented and verified.

## Testing Strategy

- **Unit tests (offline, zero external services)** under `tests/`:
  - [tests/test_validation.py](tests/test_validation.py) — Valid `SELECT`/CTE/aggregate/join queries; rejects DML/DDL, multi-statement injection, writable CTEs, `SELECT INTO`, `FOR UPDATE`, and dangerous functions; row-limit handling.
  - [tests/test_schema.py](tests/test_schema.py) — Compact schema summary formatting and foreign-key relationship rendering from mocked DB metadata.
  - [tests/test_llm.py](tests/test_llm.py) — Ollama request payload (structured JSON format, history compaction), response parsing (`query`/`clarify`/`refuse`), token usage extraction, and graceful handling of malformed JSON or HTTP errors.
  - [tests/test_database.py](tests/test_database.py) — Read-only session/transaction setup, empty result vs. execution error separation, row truncation flag, and credential redaction.
  - [tests/test_formatting.py](tests/test_formatting.py) — Rendering of all 5 outcomes, guaranteeing SQL + rows visibility and zero fabricated rows on empty/error/clarification states.
  - [tests/test_agent.py](tests/test_agent.py) — End-to-end turn orchestration with fake LLM and fake DB: multi-turn follow-up context propagation, single bounded repair retry on validation/DB error, clarification flow, refusal flow, and telemetry failure isolation.
  - [tests/test_telemetry.py](tests/test_telemetry.py) — Expanded tests verifying nested observation calls, token usage forwarding, and total no-op/exception resilience.
  - [tests/test_evaluation.py](tests/test_evaluation.py) — Semantic result comparison (row/numeric matching independent of aliases), no-fabrication grader, and Langfuse-disabled offline execution.
- **Acceptance tests** (`pytest -m acceptance`, live local stack):
  - [tests/test_acceptance.py](tests/test_acceptance.py) — Runs the 2025 category revenue + `"What about store 2?"` two-turn flow and read-only enforcement check against the live Dockerized Pagila DB and local Ollama model (skipped cleanly when live services are not running unless explicitly invoked with live env).
- **Verification commands**:
  - `make bootstrap`, `make check-fast`, `make verify`, `make evaluate`, and a manual end-to-end trace audit in Langfuse when credentials are provided.
