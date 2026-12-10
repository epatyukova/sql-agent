# /checkpoint

Create a resumable handoff under `.harness/checkpoints/` containing:

```text
stage:
active_plan: .cursor/plans/<current-plan>.plan.md
completed:
files_changed:
checks:
known_issues:
next_task:
```

Use exact commands and observed results. If a check was not run, say `not run`.
