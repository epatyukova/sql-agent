# /pr

Prepare a pull request summary for the current branch. Do not commit, push, create a PR, or change files unless the user explicitly asks.

1. Inspect `git status` and `git diff main...HEAD`.
2. Read the active `.cursor/plans/` file and identify the completed acceptance criteria.
3. Confirm the relevant local checks and evaluations were run.
4. Summarize the change, test evidence, known limitations, and any follow-up work.
5. Call out required external settings, such as branch protection or secrets, separately from repository changes.

Use this output structure:

```text
Title:

Summary:
-

Verification:
- command — result

Risks / follow-ups:
-
```

Creating or pushing a PR requires explicit user authorization in a separate request.
