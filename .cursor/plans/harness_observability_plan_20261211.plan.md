---
name: Coding Harness Observability
overview: Add privacy-conscious performance, cost, quality, and reliability observability for the coding harness while preserving the existing SQL-agent telemetry boundary.
todos:
  - id: phase-10a-schema-privacy
    content: "Phase 10A: Define schema_version 1 event dataclass, strict field/command allowlists, SECRET_PATTERNS guard, HARNESS_ARTIFACT_DIR per-run_id JSON writer in scripts/harness_telemetry.py, plus tests/test_harness_telemetry.py and evals/harness_cases.json."
    status: completed
  - id: phase-10b-local-instrumentation
    content: "Phase 10B: Add scripts/harness_run.py, add --summary-json to scripts/review_diff.py, parse JUnit XML / evaluation-live.json / git diff --numstat, and wire make ci, make evaluate-fast, make review-diff, and local-only hook telemetry with HARNESS_TELEMETRY=0 opt-out."
    status: completed
  - id: phase-10c-langfuse-integration
    content: "Phase 10C: Add optional best-effort Langfuse reporting under the coding-harness-run trace namespace using dedicated HARNESS_LANGFUSE_* env vars with guaranteed exit-code preservation."
    status: completed
  - id: phase-10d-ci-artifacts-reporting
    content: "Phase 10D: Upload redacted harness artifacts in CI without credentials, add a scheduled/manual historical metrics workflow (including GitHub PR/CI timing metrics), and document manual Langfuse dashboard setup."
    status: completed
  - id: phase-10e-baselines-thresholds
    content: "Phase 10E: Collect reporting-only baselines first, then introduce regression thresholds once sufficient history exists."
    status: completed
  - id: phase-10f-feedback-loop
    content: "Phase 10F: Convert recurring harness/review failures into deterministic tests, rules, or evals/harness_cases.json cases."
    status: completed
isProject: false
---

# Coding Harness Observability Plan

## Goal

Measure coding-harness performance, quality, reliability, and cost without requiring Langfuse credentials for ordinary CI and without logging prompts, secrets, SQL rows, or unnecessary database contents.

The SQL-agent runtime telemetry (`src/sql_agent/telemetry.py`) remains completely separate from coding-harness telemetry (`scripts/harness_telemetry.py`), keeping harness tooling outside the packaged `src/sql_agent/` runtime.

Reference: [The AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook), especially its guidance on continuous evaluations, first-pass CI success, rework, review time, hooks, and committed audit artifacts.

## Prerequisites & Branching

- Finish and commit the Phases 5–9 changes on `feat/next-change` cleanly before starting implementation.
- Start Phase 10A on its own short-lived branch cut from the latest `main` (for example, `feat/harness-observability-10a`), per `AGENTS.md` branching rules.

## Non-goals

- Do not automate parallel agents yet.
- Do not require production Langfuse credentials in normal CI.
- Do not assume Cursor exposes internal token or billing data.
- Do not commit mutable run logs or generated metrics to the repository.
- Do not capture full prompts, conversations, SQL result rows, `.env` contents, or arbitrary command output.
- Do not couple coding-harness telemetry to the `src/sql_agent/` runtime package.

## Proposed event schema (`schema_version: 1`)

Each instrumented command emits a redacted harness-run event built from a typed dataclass with an explicit field allowlist:

```json
{
  "schema_version": 1,
  "run_id": "harness-...",
  "session_id": "...",
  "environment": "local",
  "stage": "ci",
  "command": "make ci",
  "provider": "cursor",
  "model": null,
  "branch": "feat/example",
  "commit": "...",
  "plan": ".cursor/plans/example.plan.md",
  "started_at": "...",
  "duration_ms": 12345,
  "status": "passed",
  "exit_code": 0,
  "attempt": null,
  "input_tokens": null,
  "output_tokens": null,
  "estimated_cost_usd": null,
  "files_changed": 4,
  "diff_insertions": null,
  "diff_deletions": null,
  "tests_total": 66,
  "tests_passed": 66,
  "tests_failed": 0,
  "review_errors": 0,
  "review_warnings": 0
}
```

### Schema & Privacy Rules

- `environment` is restricted to `"local"` or `"ci"`.
- `command` is restricted to an allowlisted logical target name (e.g., `"make ci"`, `"make evaluate-fast"`, `"make review-diff"`, `"hook pre-commit"`, `"hook pre-push"`). Raw shell command lines and environment variable overrides are never recorded.
- Unimplemented fields remain explicitly `null` until later phases populate them.
- Serialization enforces a strict field allowlist (typed dataclass + explicit serializer) plus a defense-in-depth scan against `SECRET_PATTERNS` from `scripts/check_secrets.py` before writing local/CI artifacts or sending Langfuse telemetry; any secret match is rejected/redacted rather than persisted.
- Token and cost fields are optional. For local Ollama, record token counts and latency when available; monetary cost is `null` unless an explicit accounting policy is configured.

### Artifact Path & Worktree Isolation

- Default artifact directory: `HARNESS_ARTIFACT_DIR ?= artifacts/harness` (mirroring `EVAL_ARTIFACT_DIR ?= artifacts` in `Makefile`).
- `artifacts/` is excluded via `.gitignore` and blocked from commits by `scripts/check_staged.py`.
- Emit one immutable JSON file per run (`<HARNESS_ARTIFACT_DIR>/<run_id>.json`) rather than appending to a shared file so parallel worktrees and concurrent CI steps never clobber each other.

## Implementation phases

### Phase 10A — Schema and privacy contract

- Add `scripts/harness_telemetry.py` outside `src/sql_agent/` containing the `schema_version: 1` event dataclass, strict field and command allowlists, `SECRET_PATTERNS` defense-in-depth guard, pass-rate helper, and per-`run_id` JSON artifact writer targeting `HARNESS_ARTIFACT_DIR`.
- Define fields allowed in local artifacts, CI artifacts, and Langfuse.
- Add `tests/test_harness_telemetry.py` and `evals/harness_cases.json` proving allowlist redaction, secret rejection, missing token handling, pass-rate math, and artifact isolation.

### Phase 10B — Local instrumentation

- Add `scripts/harness_run.py` to wrap selected commands without double-wrapping:
  - `make ci`, `make evaluate-fast`, and `make review-diff` invoke `scripts/harness_run.py --stage <stage> --command "<allowlisted-name>" -- <cmd...>` directly at the target boundary (nested sub-targets do not re-wrap).
  - Support a `HARNESS_TELEMETRY=0` escape hatch to bypass wrapping/emission cleanly.
  - Guarantee `scripts/harness_run.py` always forwards the exact underlying command's exit code even if artifact writing, summary parsing, or telemetry raises.
- Extract structured metrics without scraping arbitrary stdout:
  - Parse JUnit XML (`--junitxml` / `evaluation-fast.xml`) for `tests_total`, `tests_passed`, and `tests_failed`.
  - Parse `evaluation-live.json` for service-backed evaluation summaries.
  - Add a `--summary-json <path>` option to `scripts/review_diff.py` emitting `review_errors` and `review_warnings`.
  - Read `git diff --numstat` for `files_changed`, `diff_insertions`, and `diff_deletions`.
- Optionally record local-only hook duration and allow/block results from `.githooks/pre-commit` (`scripts/pre_commit.py`) and `.githooks/pre-push` to `HARNESS_ARTIFACT_DIR` without any network/Langfuse calls so hooks stay fast per `AGENTS.md`.

### Phase 10C — Langfuse integration

- Add a separate `coding-harness-run` trace namespace in `scripts/harness_telemetry.py`.
- Use dedicated optional environment variables (`HARNESS_LANGFUSE_PUBLIC_KEY`, `HARNESS_LANGFUSE_SECRET_KEY`, `HARNESS_LANGFUSE_BASE_URL`) so harness traces target a separate Langfuse project and never implicitly mix into SQL-agent runtime traces unless explicitly opted in.
- Attach run, environment, stage, branch, commit, plan, duration, status, test, evaluation, review, and optional token metadata.
- Preserve no-op behavior when `HARNESS_LANGFUSE_*` credentials are missing.
- Ensure Langfuse outages never change the wrapped command's exit status.

### Phase 10D — CI artifacts and reporting

- Upload redacted harness (`artifacts/harness/*.json`) and evaluation reports on PRs.
- Keep ordinary CI completely credential-free.
- Add a scheduled/manual metrics workflow for historical comparisons and GitHub PR/workflow metrics (plan-to-CI time, review/merge time, first-pass CI success rate).
- External manual configuration (not repository code): configure Langfuse dashboard views for duration, pass rate, retries, review findings, and estimated cost in the dedicated harness Langfuse project.

### Phase 10E — Baselines and thresholds

Start with reporting only. After sufficient history exists, add thresholds for evaluation pass rate, first-pass CI success, command duration, secret-redaction failures, and high-risk review findings (`review_errors`).

### Phase 10F — Feedback loop

- Turn recurring harness failures into deterministic tests, rules, or evaluations.
- Add production or review incidents to `evals/harness_cases.json`.
- Track time from incident or observed failure to a permanent regression case.

## Initial metrics (by source)

### Phase 10B command wrapper (`scripts/harness_run.py`)
- Command duration by stage (`duration_ms`, `stage`).
- Evaluation pass rate and duration (`tests_total`, `tests_passed`, `tests_failed`, `duration_ms`).
- Changed-file and diff size (`files_changed`, `diff_insertions`, `diff_deletions` via `git diff --numstat`).
- Review finding count and severity (`review_errors`, `review_warnings` via `scripts/review_diff.py --summary-json`).
- Repair/retry count (`attempt`, when orchestrated retries are recorded).
- Input/output tokens when a provider exposes them (`input_tokens`, `output_tokens`).
- Estimated cost per run and per successful change when a rate card is configured (`estimated_cost_usd`).

### Phase 10B local hooks (local JSON only, no network calls)
- Hook duration and allow/block result (`stage: "hook"`, `command: "hook pre-commit" | "hook pre-push"`).

### Phase 10D GitHub workflow / API reporting
- Time from plan creation to first green CI.
- Time to first review and merge.
- First-pass CI success rate.

## Initial deterministic evaluations

Add `tests/test_harness_telemetry.py` and `evals/harness_cases.json` covering:
- Disabled telemetry / `HARNESS_TELEMETRY=0` and missing `HARNESS_LANGFUSE_*` credentials.
- Langfuse outages (never altering wrapped exit codes).
- Correlated `run_id` and per-run artifact isolation under `HARNESS_ARTIFACT_DIR`.
- Preserved exit codes for passing and failing wrapped commands.
- Strict field allowlist, allowlisted `command` names, and `SECRET_PATTERNS` redaction/rejection.
- Missing token/cost data (`null` handling).
- Pass-rate calculation (`tests_passed / tests_total`, empty/zero-test edge cases).
- Repository metadata (`branch`, `commit`, `plan`, `environment`).

## CI triggers

- Run `tests/test_harness_telemetry.py` directly inside `ci.yml` (`make ci` and `make evaluate-fast`) so deterministic harness checks execute on every PR without path-filter pitfalls.
- Do **not** mark any path-filtered workflow as a required status check in `.github/BRANCH_PROTECTION.md` (skipped path-filtered workflows leave required checks pending).
- If an additional informational harness-config workflow uses path filters, trigger on:

```text
AGENTS.md
.cursor/**
.githooks/**
.github/**
scripts/**
Makefile
evals/**
```

Keep live model/provider cost evaluation scheduled or manual until the data source and privacy policy are stable.

## Acceptance criteria

- Coding-harness telemetry lives in `scripts/harness_telemetry.py` (outside `src/sql_agent/`) and preserves strict separation from runtime SQL-agent telemetry.
- Instrumented commands expose `schema_version: 1`, `environment`, `duration_ms`, `status`, `exit_code`, `stage`, allowlisted `command`, `branch`, `commit`, `plan`, and structured test/evaluation/review summaries (`tests_total`, `tests_passed`, `tests_failed`, `review_errors`, `review_warnings`).
- Harness artifacts are written as per-`run_id` JSON files under `HARNESS_ARTIFACT_DIR` (`artifacts/harness`) and remain untracked/uncommittable.
- Langfuse is optional, best-effort, and isolated via `HARNESS_LANGFUSE_*` env vars.
- Ordinary CI does not require Langfuse credentials.
- Harness artifacts contain no secrets, prompts, SQL rows, raw shell command lines, or arbitrary command output (enforced by allowlist + `SECRET_PATTERNS` guard).
- A telemetry or artifact-write failure cannot turn a passing command into a failing command or alter its exit code.
- The first implementation reports metrics without enforcing thresholds; thresholds are added only after a baseline exists.
