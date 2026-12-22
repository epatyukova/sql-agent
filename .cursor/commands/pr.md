# /pr

Prepare an Entire trail summary for the current branch. Do not commit, push, create a trail or pull request, or change files unless the user explicitly asks.

1. Inspect `git status` and `git diff origin/main...HEAD`.
2. Read the active `.cursor/plans/` file and identify the completed acceptance criteria.
3. Confirm the relevant local checks and evaluations were run.
4. Summarize the change, test evidence, known limitations, and any follow-up work.
5. Call out required external settings, such as Entire gates or GitHub CI secrets, separately from repository changes.
6. Treat Entire as the review forge. A GitHub pull request is only for CI.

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

Creating or pushing a trail requires explicit user authorization in a separate request.
