# Project rules

- This is a terminal-first, single-user, read-only SQL agent.
- Keep model calls, SQL validation, database execution, formatting, evaluation, and telemetry separate.
- Never let model output bypass SQL validation or the read-only database role.
- Keep Langfuse optional at runtime; telemetry failure must not fail a user query.
- Follow the commands in `AGENTS.md` and the Makefile before inventing new workflows.
