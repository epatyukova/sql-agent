---
stage: phase-9-worktree-and-parallel-agent-guidance
active_plan: .cursor/plans/terminal_sql_agent_plan_e3e2736f.plan.md
completed:
  - Documented one vertical slice per branch or worktree.
  - Documented disjoint file ownership and no shared mutable generated state.
  - Documented integration-agent review and combination responsibilities.
  - Required the same CI-equivalent checks in every worktree.
  - Explicitly deferred parallel-agent automation.
files_changed:
  - AGENTS.md
  - README_HARNESS.md
  - .harness/workboard.json
  - .harness/checkpoints/003-phase-8-evaluation-ci.md
  - .harness/checkpoints/004-phase-9-worktree-guidance.md
checks:
  - command: "UV_CACHE_DIR=/tmp/sql-agent-uv-cache RUFF_CACHE_DIR=/tmp/sql-agent-ruff-cache MYPY_CACHE_DIR=/tmp/sql-agent-mypy-cache COVERAGE_FILE=/tmp/sql-agent-coverage make ci && EVAL_ARTIFACT_DIR=/tmp/sql-agent-eval-artifacts UV_CACHE_DIR=/tmp/sql-agent-uv-cache RUFF_CACHE_DIR=/tmp/sql-agent-ruff-cache COVERAGE_FILE=/tmp/sql-agent-coverage make evaluate-fast && python3 -m json.tool .harness/workboard.json >/dev/null && git diff --check"
    result: passed
known_issues: []
next_task: Review the Phase 5-9 diff, commit it on the feature branch, and open a pull request.
