# Repository harness

This repository includes a lightweight development harness for building the SQL agent incrementally. It keeps project conventions, tests, evaluations, observability, and handoff state visible in the repository.

## Repository baseline

- Default branch: `main`; the repository is connected to `origin/main`.
- Dependency management: `uv` with a present and currently valid `uv.lock`.
- Local gates: the Makefile provides formatting, linting, typing, unit, acceptance, architecture, hygiene, security, and evaluation commands.
- CI-equivalent gate: `make ci` runs the fast checks plus lockfile and secret integrity checks.
- Provider boundary: the current application uses its configured local model runtime; provider-specific integration remains outside the offline unit-test gate.
- Services: PostgreSQL/Pagila is Dockerized; acceptance tests are service-dependent.
- Current gaps: the live acceptance workflow is manual because it downloads and starts the local model runtime; automated PR review is deterministic/static and still benefits from human review or optional Cursor Bugbot/Codex review.

## What exists

- `AGENTS.md` — short repository map and development conventions.
- `.cursor/rules/` — persistent project and testing rules.
- `.cursor/commands/` — reusable `/test`, `/tdd`, `/evaluate`, and `/checkpoint` workflows.
- `.cursor/commands/review.md` and `.cursor/commands/pr.md` — independent review and trail-summary workflows that do not mutate or publish changes.
- `.github/workflows/codeql.yml` — CodeQL analysis for Python on pull requests, pushes to `main`, and a weekly schedule.
- `.github/workflows/pr-review.yml` — required, non-mutating PR gate that runs the deterministic risk scanner in `scripts/review_diff.py`, loaded from the base branch so a PR cannot change the rules applied to itself. Tests and audits stay in `ci.yml` and `security.yml`.
- `scripts/review_diff.py` — changed-line checks for unsafe SQL, write statements, secret exposure, direct Langfuse imports, and missing tests.
- `.githooks/pre-commit` — fast staged-file checks for formatting, lint, secrets, and generated artifacts, run against the staged index content rather than working-tree files.
- `.githooks/pre-push` — offline (`UV_OFFLINE=1`) `make check-fast` gate; it does not require PostgreSQL or Ollama. It checks the current checkout and warns when that differs from the commits being pushed.
- `make evaluate-fast` — deterministic PR evaluation suite with a JUnit XML artifact.
- `make evaluate` — service-backed evaluation with a redacted JSON report. `make publish-evaluate` validates that report and can send scores to Langfuse from a separate job.
- `scripts/harness_telemetry.py`, `scripts/harness_run.py`, and `scripts/harness_metrics.py` — coding-harness observability kept outside `src/sql_agent/`, writing per-`run_id` redacted JSON artifacts to `HARNESS_ARTIFACT_DIR` (`artifacts/harness`).
- `.github/workflows/harness-metrics.yml` — scheduled/manual workflow for historical harness and GitHub PR/CI timing metrics (not a required PR status check). It runs only from `main`, checks out `main`, builds history only from trusted runs (`ci.yml` pushes to `main` and manually dispatched `acceptance.yml` runs on `main`), records per-source download coverage and the GitHub history window in the report, and receives `HARNESS_LANGFUSE_*` secrets only on manual dispatch of `main`.
- `evals/harness_cases.json` and `tests/test_harness_telemetry.py` — deterministic harness telemetry, redaction, and incident-regression evaluations.
- `.harness/workboard.json` — current lifecycle and next-task metadata.
- `.harness/checkpoints/` — conventions for resumable handoffs.
- `evals/cases.json` — behavioral evaluation cases for questions, follow-ups, and no-fabrication behavior.
- `src/sql_agent/telemetry.py` — optional Langfuse instrumentation with a no-op fallback.
- `tests/` — tests for the harness itself that do not require external services.

## Architecture

```text
Coding agent
    ├── repository map and rules (.cursor/, AGENTS.md)
    ├── bounded work state (.harness/)
    ├── implementation tests (tests/)
    └── behavioral evaluations (evals/)
             │
             ▼
      SQL-agent adapter
             │
             └── optional Langfuse observations
```

The harness is deliberately outside the future runtime agent. It does not provide inference, database access, chat persistence, or a web interface.

## Development loop

1. Plan one bounded slice in Cursor Plan Mode; `.cursor/plans/` is the only plan source of truth.
2. Use `/tdd` to add a focused test before implementation where practical.
3. Implement the smallest slice and run `/test`.
4. Run `/evaluate` when the slice changes agent behavior.
5. Run `/review` from a separate context before merging any change to `main`.
6. Use `/checkpoint` to record exact checks, known issues, the next task, and the active plan.

The workflow is: `Plan → TDD slice → Implement → Evaluate → Review → Checkpoint`.

Pull requests also run CodeQL and the project-specific automated reviewer. These workflows report findings only; they do not edit, merge, or push code.

Evaluation cases should grade behavior and result semantics rather than exact SQL formatting. Failed queries and empty results must remain distinct, and the agent must never invent rows.

Evaluation is split into two lanes:

- Fast deterministic checks run on every PR and do not require PostgreSQL, Ollama, or Langfuse.
- Service-backed checks run manually and cover real database queries and multi-turn model behavior. That live job stays free of Langfuse credentials. A separate fresh runner validates the redacted report and, when secrets are configured, publishes scores without starting Pagila, Ollama, or the agent.

The fast lane uploads `evaluation-fast.xml`. The service-backed lane uploads `evaluation-live.json`, which contains outcomes and scores but no generated SQL, database rows, or full prompts.

## Observability

`src/sql_agent/telemetry.py` wraps Langfuse behind a small application-neutral interface. When Langfuse credentials are unavailable, it becomes a no-op implementation so local tests and development continue to work.

The intended observation structure is:

```text
session
└── agent turn
    ├── model generation
    ├── SQL validation
    ├── database execution
    └── response formatting
```

The runtime agent is implemented; evaluation traces and scores are emitted best-effort when Langfuse credentials are configured.

Langfuse outages are isolated from application behavior: the no-op fallback and telemetry resilience tests remain part of the deterministic lane, while live traces are optional.

### Coding-harness observability

Coding-harness telemetry lives in `scripts/harness_telemetry.py` and `scripts/harness_run.py` (strictly outside `src/sql_agent/`). Instrumented targets (`make ci`, `make evaluate-fast`, `make evaluate`, `make review-diff`, and local-only git hooks) emit one redacted `schema_version: 1` JSON artifact per run under `HARNESS_ARTIFACT_DIR` (`artifacts/harness/<run_id>.json`).

- Set `HARNESS_TELEMETRY=0` to disable harness wrapping and artifact emission locally.
- Git hooks run their Python scripts through `uv run --locked --no-sync python`, never the system `python3`; hook telemetry never blocks a commit or push.
- Runtime `LANGFUSE_*` secrets reach CI only through the publish job of a manually dispatched acceptance run on `main`, which checks out `main` and runs only after a live evaluation report exists.
- Ordinary PR CI (`ci.yml`) uploads redacted artifacts with zero Langfuse credentials; `pr-review.yml` stays a lean trusted-reviewer gate and does not emit harness artifacts.
- Optional Langfuse reporting uses dedicated `HARNESS_LANGFUSE_PUBLIC_KEY`, `HARNESS_LANGFUSE_SECRET_KEY`, and `HARNESS_LANGFUSE_BASE_URL` env vars under the `coding-harness-run` trace namespace so harness traces remain isolated from runtime SQL-agent traces.
- `scripts/harness_metrics.py` reports baselines without enforcing thresholds by default; opt-in threshold enforcement activates only with `--check-thresholds --thresholds <file>` once sufficient history (`min_runs`) exists.
- **External manual configuration (not repository code):** In the dedicated harness Langfuse project, configure dashboard views filtering on trace name `coding-harness-run` for stage duration (`harness_duration_ms`), evaluation pass rate (`harness_pass_rate`), retries (`metadata.attempt`), review findings (`harness_review_errors`), and optional estimated cost (`metadata.estimated_cost_usd`).

## Parallel worktrees and agents

- Assign one vertical slice to each branch or worktree. Keep the slice independently testable and reviewable.
- Prefer disjoint file ownership. If two slices need the same file, coordinate the ownership before editing it.
- Do not share mutable generated files, caches, local databases, evaluation artifacts, or `.env` files between worktrees.
- An integration agent or maintainer reviews the individual changes, resolves conflicts, and combines them; implementation agents do not merge parallel work by assumption.
- Every worktree must run the same CI-equivalent checks before integration: `make ci`, plus `make evaluate-fast` when evaluation behavior or harness files change.
- Do not add parallel-agent automation until the CI and review gates are stable and the ownership protocol has been exercised manually.

## Checks

Use the project’s Makefile as the source of truth for checks:

```bash
make ci
make check-fast
make test
make evaluate
```

Record the exact command and observed result in a checkpoint; do not infer success from configuration alone.
