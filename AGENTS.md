# Sql-agent

## Commands
- Bootstrap dependencies and hooks: `make bootstrap` (healthy output: `uv sync` completes and the local hooks path is configured)
- Build: `uv sync --locked --all-groups` (this is an interpreted Python application; there is no separate compile step)
- Test: `make test`
- Lint: `make lint`
- Run: `make run`
- Standard verification: `make verify`
- Fast local checks: `make check-fast`
- CI-equivalent checks: `make ci`
- Acceptance tests: `make acceptance`
- Fast deterministic evaluations: `make evaluate-fast`
- Service-backed evaluations: `make evaluate` (requires PostgreSQL and Ollama)
- Integrity checks: `make integrity`
- Security/dependency audit: `make audit`
- Changed-line PR risk review: `make review-diff BASE_REF=<base> HEAD_REF=<head>`
- Pre-commit checks: `make pre-commit` (staged files only)

The project uses `uv` and requires both `pyproject.toml` and `uv.lock`. When dependencies or tool configuration change, update `pyproject.toml`, run `uv lock`, then run `uv sync --locked --all-groups`. Never hand-edit `uv.lock`; use `uv lock --check` to verify it is current. The Makefile's `--locked --no-sync` commands intentionally run only against the already-synchronized locked environment.

## Conventions
- Python 3.11, `src/` layout, `uv` for dependency management, Ruff for formatting/linting, mypy for typing, and pytest for tests.
- A root `.gitignore` must be present before implementation work continues. It must exclude Python caches, `.venv/`, tool caches, local environment files such as `.env`, coverage/build output, and OS-generated files such as `.DS_Store`.
- Keep runtime dependencies in the project dependency list and tooling in a development dependency group. Register pytest markers such as `acceptance` in `pyproject.toml`.
- Keep application code under `src/sql_agent/`, tests under `tests/`, and repository checks under `scripts/`.
- `make format` may modify Python files; `make lint` is check-only. `make check-fast` is suitable for focused local iteration, `make ci` is the CI-equivalent gate, while `make verify` includes the full standard test, architecture, and hygiene suite.
- `make audit` and `make integrity` are additional checks and are not included in `make verify` unless the workflow explicitly requires them.
- The pre-commit hook must stay fast and staged-file-only. The pre-push hook runs `make check-fast`; neither hook starts PostgreSQL or Ollama.
- Ordinary CI must not require Langfuse credentials. Optional Langfuse secrets may reach CI only on manual dispatch of `main`: runtime `LANGFUSE_*` through the acceptance publish job, and harness `HARNESS_LANGFUSE_*` through a harness-metrics run that checks out `main`. Scheduled runs stay credential-free.
- Coding-harness telemetry stays in `scripts/harness_*.py`, outside `src/sql_agent/`, and must never block a hook, check, or query. See `README_HARNESS.md` for artifacts, opt-out, and credentials.

## Branching
- Keep the default branch stable. Once the repository has an initial commit, start each independent change on a short-lived branch from the latest default branch. The initial repository bootstrap can go directly on the default branch.
- Use a descriptive, lowercase branch name with hyphens and a prefix such as `feat/`, `fix/`, `docs/`, or `chore/` (for example, `docs/branching-rules`).
- Stay on the current branch for follow-up work on the same change. Before switching branches, check `git status` and preserve unrelated uncommitted changes; use a separate worktree if needed.
- When submitting work for review, target the default branch unless the change depends on an unmerged branch. Run the relevant checks before requesting review, and do not force-push shared branches.

## Remotes and reviews
- `origin` is the Entire repository `et/clientrescue/sql-agent`. Entire `main` is the default branch for review and merge.
- Open reviews as Entire trails with `entire trail create`. Do not open a GitHub pull request as the review.
- GitHub `epatyukova/sql-agent` is the CI backend only. After a trail exists, create or link a GitHub pull request so the existing GitHub checks can run. Prefer `entire trail ci-pr` when that command supports this repository. If that command is unavailable, stop and ask the user for explicit authorization before pushing to `https://github.com/epatyukova/sql-agent.git`. Never push to GitHub without that confirmation. Create a GitHub pull request only from an existing trail, and only when GitHub `main` remains blocked by branch protection.
- Before merging into `main`, publishing a branch, or opening a review, confirm with the user whether the change stays local or should be pushed and submitted for review.
- A local merge into `main` is not a published review. Report the trail URL, and the CI pull request URL when one exists.

## Planning and decision history

- Keep bounded plans only under Cursor's native `.cursor/plans/` directory. Do not create or maintain a second plan directory under `.harness/`.
- Use `.harness/checkpoints/` for resumable handoffs and `.harness/workboard.json` only for `active_plan`, `current_stage`, `last_verified_green_command`, `known_blocker`, and `next_bounded_task`.
- Follow the workflow: Plan → TDD slice → Implement → Evaluate → Review → Checkpoint.
- Keep this file as a repository map. Put detailed behavior in source modules, tests, and plans.


## Architecture

- Keep model calls, SQL validation, database execution, formatting, evaluation, and telemetry in separate modules.
- Langfuse is best-effort observability; a telemetry outage must not fail a user query.
- Import the Langfuse SDK only inside the resilient adapters: `src/sql_agent/telemetry.py` (runtime) and `scripts/harness_telemetry.py` (coding harness). Every other module calls those adapters.


## Verifying your work

- Use `/tdd` for new behavior, `/evaluate` for agent behavior, and `/checkpoint` before handing off interrupted work.
- Use `/review` for an independent diff review and `/pr` to prepare a review summary; neither command commits, pushes, or creates a trail or pull request without explicit authorization.
- Record exact commands and observed results. Never claim a check passed unless it was run.

## Review policy

- The implementation agent must not be the sole authority that declares its own work complete.
- Run `/review` from a separate context before merging any change to `main`.
- Review changes against the active `.cursor/plans/` acceptance criteria and run the relevant checks.
- Treat SQL safety, read-only database enforcement, result integrity, telemetry resilience, and test coverage as blocking review areas.

## Parallel worktrees and agents

- Follow the worktree ownership and integration protocol in `README_HARNESS.md`; parallel-agent automation is intentionally deferred.


## Things AGENTS get wrong
- Do not run `uv run --no-sync` before `pyproject.toml`, `uv.lock`, and the synchronized environment exist.
- Do not bypass `--locked` or regenerate `uv.lock` as an incidental side effect of a check.
- Do not treat GitHub as the review forge. `gh` talks to GitHub, `origin` is Entire, and a missing GitHub pull request does not mean the trail is missing.
- Do not add `import langfuse` or `from langfuse import ...` outside the resilient adapters. The PR review runs `python "$TRUSTED_DIR/review_diff.py" --base "$BASE_REF" --head "$HEAD_REF"`, with `review_diff.py` loaded from the base branch, and fails the line with `Langfuse must be accessed through the resilient telemetry adapter`. That check currently flags `scripts/harness_telemetry.py` (`from langfuse import Langfuse`) and `tests/test_harness_telemetry.py` (`import langfuse`) whenever those lines are part of the diff and the base reviewer does not already allow them. Keep the SDK import lazy and inside `try`/`except` in `src/sql_agent/telemetry.py` and `scripts/harness_telemetry.py` only. Call `Telemetry` or `HarnessTelemetry` from every other module. A same-PR edit to `ALLOWED_LANGFUSE_MODULES` does not clear the error, because CI applies the base branch's reviewer to the PR. Land an allowlist change on the default branch in a diff that adds no Langfuse import, then rebase, before adding a new import line.
