---
stage: phase-10-coding-harness-observability
active_plan: .cursor/plans/harness_observability_plan_20261211.plan.md
completed:
  - Implemented schema_version 1 event dataclass, strict field/command allowlists, SECRET_PATTERNS guard, and per-run_id JSON artifact writer in scripts/harness_telemetry.py (outside src/sql_agent/).
  - Added scripts/harness_run.py, --summary-json in scripts/review_diff.py, structured JUnit/evaluation-live/review/numstat parsers, Makefile instrumentation (ci, evaluate-fast, review-diff), and local-only hook telemetry with HARNESS_TELEMETRY=0 opt-out.
  - Integrated optional best-effort Langfuse reporting under the coding-harness-run namespace via dedicated HARNESS_LANGFUSE_* env vars with guaranteed exit-code preservation.
  - Updated ci.yml and pr-review.yml to upload redacted harness artifacts without Langfuse credentials, added scheduled/manual harness-metrics.yml, and documented manual Langfuse dashboard setup.
  - Added scripts/harness_metrics.py supporting reporting-only baselines, opt-in threshold evaluation after min_runs history, GitHub PR/CI latency metrics, and incident-to-regression tracking.
  - Added evals/harness_cases.json and tests/test_harness_telemetry.py covering privacy redaction, secret rejection, Langfuse outages, exit-code preservation, artifact isolation, thresholds, and incident feedback.
files_changed:
  - scripts/harness_telemetry.py
  - scripts/harness_run.py
  - scripts/harness_metrics.py
  - scripts/review_diff.py
  - scripts/pre_commit.py
  - .githooks/pre-push
  - Makefile
  - .env.example
  - .github/workflows/ci.yml
  - .github/workflows/pr-review.yml
  - .github/workflows/harness-metrics.yml
  - evals/harness_cases.json
  - tests/test_harness_telemetry.py
  - tests/test_scripts.py
  - AGENTS.md
  - README_HARNESS.md
  - .harness/workboard.json
  - .harness/checkpoints/005-phase-10-harness-observability.md
checks:
  - command: "HARNESS_ARTIFACT_DIR=/tmp/sql-agent-phase10-harness EVAL_ARTIFACT_DIR=/tmp/sql-agent-phase10-eval make ci"
    result: passed (83 passed, 2 deselected; ruff, mypy strict on 32 files, uv lock, secret scan)
  - command: "HARNESS_ARTIFACT_DIR=/tmp/sql-agent-phase10-harness EVAL_ARTIFACT_DIR=/tmp/sql-agent-phase10-eval make evaluate-fast"
    result: passed (68 passed)
  - command: "HARNESS_ARTIFACT_DIR=/tmp/sql-agent-phase10-harness make review-diff BASE_REF=main HEAD_REF=HEAD"
    result: passed (0 errors, 0 warnings)
  - command: "make architecture && make hygiene"
    result: passed (2/2 import-linter contracts, deptry, vulture, secret scan)
known_issues: []
next_task: Run independent /review on the Phase 10 diff before committing and opening a pull request.
