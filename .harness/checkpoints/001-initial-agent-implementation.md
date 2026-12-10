# Checkpoint 001: Initial Terminal SQL Agent Implementation

stage: verify
active_plan: .cursor/plans/terminal_sql_agent_plan_e3e2736f.plan.md
completed:
  - Set up project foundation (`pyproject.toml`, `uv.lock`, `.gitignore`, `.env.example`, `.githooks/pre-commit`, `scripts/check_secrets.py`, `Makefile` recipes including `check-fast`, `evaluate`, `db-up`, `db-down`, `db-reset`, and `README.md`).
  - Added Dockerized PostgreSQL 18 + `postgresql-18-pgvector` Pagila setup (`docker-compose.yml`, `docker/postgres/Dockerfile`, `docker/postgres/init/01-load-pagila.sh`, `docker/postgres/init/02-create-readonly-role.sh`) bound to host port `55432`, with verified 2025 rental/payment data and restricted `pagila_readonly` role (`default_transaction_read_only = on`, `statement_timeout = '5000ms'`).
  - Implemented separated runtime modules under `src/sql_agent/`: `models.py`, `config.py`, `validation.py` (`sqlglot` read-only AST validation), `database.py` (`psycopg` read-only transaction executor), `schema.py` (compact base-table/FK/date-range introspection excluding `payment_p*` child partitions), `llm.py` (Ollama structured JSON client tuned for `qwen2.5-coder:3b`), `formatting.py` (Rich deterministic renderer with zero row fabrication), `telemetry.py` (best-effort Langfuse v5 instrumentation with nested observations, token usage, scores, dataset sync, and no-op fallback), `agent.py` (multi-turn orchestrator with 1 bounded repair retry), `cli.py` / `__main__.py` / `__init__.py` (interactive terminal REPL), and `evaluation.py` (semantic offline evaluation runner).
  - Expanded `evals/cases.json` to 5 behavioral cases (6 turns) and added offline unit tests across all modules plus live acceptance tests (`tests/test_acceptance.py`).
  - Committed the slice as `a1dfa03` (`inital agent implementation`).

files_changed:
  - `.cursor/plans/terminal_sql_agent_plan_e3e2736f.plan.md`
  - `.env.example`
  - `.githooks/pre-commit`
  - `.gitignore`
  - `.harness/plans/001-terminal-sql-agent.md`
  - `.harness/workboard.json`
  - `Makefile`
  - `README.md`
  - `docker-compose.yml`
  - `docker/postgres/Dockerfile`
  - `docker/postgres/init/01-load-pagila.sh`
  - `docker/postgres/init/02-create-readonly-role.sh`
  - `evals/cases.json`
  - `pyproject.toml`
  - `scripts/check_secrets.py`
  - `src/sql_agent/__init__.py`
  - `src/sql_agent/__main__.py`
  - `src/sql_agent/agent.py`
  - `src/sql_agent/cli.py`
  - `src/sql_agent/config.py`
  - `src/sql_agent/database.py`
  - `src/sql_agent/evaluation.py`
  - `src/sql_agent/formatting.py`
  - `src/sql_agent/llm.py`
  - `src/sql_agent/models.py`
  - `src/sql_agent/schema.py`
  - `src/sql_agent/telemetry.py`
  - `src/sql_agent/validation.py`
  - `tests/test_acceptance.py`
  - `tests/test_agent.py`
  - `tests/test_config.py`
  - `tests/test_database.py`
  - `tests/test_evaluation.py`
  - `tests/test_formatting.py`
  - `tests/test_llm.py`
  - `tests/test_schema.py`
  - `tests/test_telemetry.py`
  - `tests/test_validation.py`
  - `uv.lock`

checks:
  - `make bootstrap`: passed (`uv sync --locked --all-groups` installed 55 packages; local hooks path set to `.githooks`).
  - `make format && SQL_AGENT_REQUIRE_LIVE=1 make verify && make evaluate && make integrity`: passed
    - `ruff format --check .`: passed (52 files formatted)
    - `ruff check .`: passed (0 issues)
    - `mypy src tests scripts`: passed (0 issues in 24 source files)
    - `pytest -m "not acceptance" --cov --cov-report=term-missing`: passed (53 passed, 2 deselected, 76% total coverage)
    - `SQL_AGENT_REQUIRE_LIVE=1 pytest -m acceptance`: passed (2 passed in 10.29s against live Pagila PG18 on port `55432` and Ollama `qwen2.5-coder:3b`)
    - `lint-imports --no-cache`: passed (2/2 architecture contracts kept)
    - `deptry .`: passed (0 dependency issues)
    - `vulture`: passed (0 dead code findings)
    - `python scripts/check_secrets.py`: passed
    - `uv lock --check`: passed
    - `make evaluate`: passed (6/6 evaluation turns passed against live Pagila PG18 and Ollama `qwen2.5-coder:3b`)
  - Live Langfuse trace and dataset audit (with real `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`): not run (credentials were not configured during the initial verification pass).
  - `make audit`: not run
  - `make mutation`: not run

known_issues:
  - Live Langfuse trace export and dataset/score sync have been verified via mocked unit tests (`tests/test_telemetry.py`) and no-op fallback, but have not yet been audited against a live Langfuse project (a local `.env` now exists and can be used to verify live traces).
  - `cli.py` interactive REPL loop has low unit test coverage (25%) because terminal input handling was exercised manually/via runtime wiring rather than scripted REPL tests.
  - Docker Pagila uses host port `55432` by default because ports `5432` and `5433` were occupied locally.

next_task: Run `make evaluate` and a short `make run` session with live Langfuse credentials in `.env`, fetch the emitted traces from Langfuse to self-audit observation hierarchy, token usage, session grouping, and eval scores, and add focused CLI REPL unit tests if any gaps remain.
