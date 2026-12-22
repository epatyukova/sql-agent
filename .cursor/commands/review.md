# /review

Review the current branch against Entire `origin/main` without modifying files.

1. Inspect `git status`, `git diff origin/main...HEAD`, and the relevant plan under `.cursor/plans/`.
2. Run the narrowest relevant tests, then `make ci` when the change is broad enough.
3. Check the project review criteria below.
4. Report findings ordered by severity with file paths and line numbers.
5. Separate blocking defects, test gaps, and non-blocking suggestions.

## Project review criteria

- SQL safety: model output cannot bypass validation; writes, multi-statements, dangerous functions, and locking clauses remain rejected.
- Database safety: execution remains read-only, bounded, timed, and does not leak credentials.
- Result integrity: errors and empty results are distinct; no rows are invented.
- Session behavior: follow-up questions preserve relevant prior context without persistent chat history.
- Observability: Langfuse remains optional and telemetry failures do not fail user requests; secrets and unnecessary database contents are not recorded.
- Tests: new behavior has focused tests and relevant evaluation coverage.
- Scope: no web UI, persistent history, writes, or unrelated refactor is introduced.

Do not approve a change solely because tests pass; inspect the diff and acceptance criteria.
