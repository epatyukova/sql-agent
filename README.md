# sql-agent

A local, read-only, multi-turn terminal SQL agent for the Pagila DVD rental database, running local inference in Ollama (~3B model) with optional best-effort Langfuse observability and offline semantic evaluations.

## Prerequisites

- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/)
- Docker (for the local PostgreSQL + Pagila container)
- [Ollama](https://ollama.com/) running locally with `qwen2.5-coder:3b`:

```bash
ollama pull qwen2.5-coder:3b
```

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

## Verification Commands

- Fast local checks (formatting, lint, mypy, unit tests): `make check-fast`
- Full standard verification suite: `make verify`
- Live end-to-end acceptance tests: `make acceptance`
- Lockfile and secret scan: `make integrity`
