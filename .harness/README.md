# Development harness state

This directory stores small, committed coordination artifacts for long or interrupted coding tasks.

- `workboard.json` is the machine-readable current task state.
- `checkpoints/` contains resumable handoffs with verified checks.
- `.harness/` does not contain plans. Cursor plans under `.cursor/plans/` are the single source of truth.

Cursor Plan Mode owns implementation plans under `.cursor/plans/`. The workboard's `active_plan` field points to the current Cursor plan.

The workboard is intentionally small and contains only `active_plan`, `current_stage`, `last_verified_green_command`, `known_blocker`, and `next_bounded_task`. Detailed history belongs in checkpoints.

The standard workflow is:

```text
Plan → TDD slice → Implement → Evaluate → Review → Checkpoint
```

This is coordination metadata, not application runtime state.
