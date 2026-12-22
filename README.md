# sql-agent

A local, read-only, multi-turn terminal SQL agent for the Pagila DVD rental database, running local inference in Ollama (~3B model) with optional best-effort Langfuse observability and offline semantic evaluations.

## Prerequisites

- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/)
- Docker (for the local PostgreSQL + Pagila container)
- [Ollama](https://ollama.com/) running locally with `qwen2.5-coder:3b`:

```bash
ollama pull qwen2.5-coder:3b
```

- Optional: the Entire CLI, installed from the [official Entire installation guide](https://docs.entire.com/cli/installation)

## Quick Start

1. Bootstrap dependencies and local git hooks:

```bash
make bootstrap
```

2. Configure environment variables (optional — defaults match the Docker Compose Pagila container):

```bash
cp .env.example .env
```

3. Start local PostgreSQL with Pagila (includes 2025 rental/payment data and a restricted `pagila_readonly` role):

```bash
make db-up
```

4. Launch the interactive terminal agent:

```bash
make run
```

Example session:

```text
sql-agent> Which film categories earned the most rental revenue in 2025?
sql-agent> What about store 2?
```

REPL commands: `/help`, `/schema`, `/reset`, `/exit`.

## Langfuse Observability & Evaluation

Langfuse is optional and best-effort — missing credentials or telemetry outages never fail a user query. To enable tracing and evaluation score logging, set these variables in `.env`:

```bash
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

Run the behavioral evaluation suite (`evals/cases.json`) against the local Pagila database and Ollama model:

```bash
make evaluate
```

## Reviews

Reviews land on Entire trails for `et/clientrescue/sql-agent`. GitHub pull requests on `epatyukova/sql-agent` are only for CI, and GitHub `main` stays blocked by branch protection. Agents must get explicit authorization before pushing to GitHub. See `AGENTS.md` for the remote and confirmation rules.

## Entire session tracking

Entire is present in this repository as optional developer tooling. Shared settings keep it off until a contributor opts in:

- `.entire/settings.json` sets `enabled` and `telemetry` to `false`, so cloning the repo does not start session capture or anonymous CLI analytics.
- Checkpoint storage uses Entire's default `git-refs` backend. Entire's docs say those refs are pushed with `git push` by default, so the shared settings also set `strategy_options.push_sessions` to `false`. Checkpoints then stay on the machine that captured them.
- Personal overrides belong in `.entire/settings.local.json`, which `.entire/.gitignore` already excludes from Git.

To enable Entire only for your clone, create `.entire/settings.local.json`:

```json
{
  "enabled": true,
  "telemetry": false
}
```

Leave `push_sessions` off unless you explicitly want checkpoint refs uploaded.

Cursor hooks in `.cursor/hooks.json` resolve `entire` from `PATH` and skip cleanly when the CLI is absent. That matches Entire's generated hook style. A pinned absolute path would be machine-specific, and a version check would not stop a shadowed binary. Install the CLI only from a trusted source, then confirm the binary your shell will run:

```bash
command -v entire
entire version
```

`entire version` should print an `Entire CLI` release line. If `command -v entire` points at an unexpected path, fix `PATH` before enabling Entire.

## Verification Commands

- Fast local checks (formatting, lint, mypy, unit tests): `make check-fast`
- Full standard verification suite: `make verify`
- Live end-to-end acceptance tests: `make acceptance`
- Lockfile and secret scan: `make integrity`
