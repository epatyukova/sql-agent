# Repository harness

This repository includes a lightweight development harness for building the SQL agent incrementally. It keeps project conventions, tests, evaluations, observability, and handoff state visible in the repository.

## Repository baseline

- Default branch: `main`; the repository is connected to `origin/main`.
- Dependency management: `uv` with a present and currently valid `uv.lock`.
- Local gates: the Makefile provides formatting, linting, typing, unit, acceptance, architecture, hygiene, security, and evaluation commands.
- CI-equivalent gate: `make ci` runs the fast checks plus lockfile and secret integrity checks.
- Provider boundary: the current application uses its configured local model runtime; provider-specific integration remains outside the offline unit-test gate.
- Services: PostgreSQL/Pagila is Dockerized; acceptance tests are service-dependent.
- Current gaps: branch protection is not configured yet; the live acceptance workflow is manual because it downloads and starts the local model runtime.

## What exists

- `AGENTS.md` — short repository map and development conventions.
- `.cursor/rules/` — persistent project and testing rules.
- `.cursor/commands/` — reusable `/test`, `/tdd`, `/evaluate`, and `/checkpoint` workflows.
- `.cursor/commands/review.md` and `.cursor/commands/pr.md` — independent review and PR-summary workflows that do not mutate or publish changes.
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

1. Define one bounded slice in Cursor Plan Mode; plans are stored under `.cursor/plans/`.
2. Use `/tdd` to add a focused test before implementation where practical.
3. Run `/test` for formatting, linting, typing, and unit tests.
4. Run `/evaluate` when the slice changes agent behavior.
5. Use `/checkpoint` to record exact checks, known issues, the next task, and the active `.cursor/plans/` file.
6. Run `/review` from a separate context before considering a substantial slice complete.

Evaluation cases should grade behavior and result semantics rather than exact SQL formatting. Failed queries and empty results must remain distinct, and the agent must never invent rows.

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

The runtime agent is not implemented yet, so the evaluation adapter and detailed observation calls will be connected as those components are added.

## Checks

Use the project’s Makefile as the source of truth for checks:

```bash
make ci
make check-fast
make test
make evaluate
```

Record the exact command and observed result in a checkpoint; do not infer success from configuration alone.
