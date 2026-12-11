---
stage: phase-8-evaluation-and-observability-in-ci
active_plan: .cursor/plans/terminal_sql_agent_plan_e3e2736f.plan.md
completed:
  - Added the deterministic PR evaluation lane with JUnit artifact upload.
  - Kept service-backed evaluation manual and added redacted JSON report upload.
  - Kept Langfuse credentials out of ordinary CI; manual evaluation accepts optional repository secrets.
  - Removed row-level diagnostic notes from Langfuse evaluator output and report artifacts.
files_changed:
  - .github/workflows/ci.yml
  - .github/workflows/acceptance.yml
  - .gitignore
  - Makefile
  - src/sql_agent/evaluation.py
  - tests/test_evaluation.py
  - AGENTS.md
  - README_HARNESS.md
  - .harness/workboard.json
  - .harness/checkpoints/003-phase-8-evaluation-ci.md
checks:
  - command: "EVAL_ARTIFACT_DIR=/tmp/sql-agent-eval-artifacts UV_CACHE_DIR=/tmp/sql-agent-uv-cache RUFF_CACHE_DIR=/tmp/sql-agent-ruff-cache COVERAGE_FILE=/tmp/sql-agent-coverage make evaluate-fast"
    result: passed
  - command: "UV_CACHE_DIR=/tmp/sql-agent-uv-cache RUFF_CACHE_DIR=/tmp/sql-agent-ruff-cache uv run --locked --no-sync ruff format --check scripts src tests"
    result: passed
  - command: "UV_CACHE_DIR=/tmp/sql-agent-uv-cache RUFF_CACHE_DIR=/tmp/sql-agent-ruff-cache uv run --locked --no-sync ruff check scripts src tests"
    result: passed
  - command: "UV_CACHE_DIR=/tmp/sql-agent-uv-cache RUFF_CACHE_DIR=/tmp/sql-agent-ruff-cache MYPY_CACHE_DIR=/tmp/sql-agent-mypy-cache COVERAGE_FILE=/tmp/sql-agent-coverage make ci"
    result: passed
known_issues: []
next_task: Run the full offline CI gate, review the Phase 5-8 diff, then commit it on the feature branch and open a pull request.
