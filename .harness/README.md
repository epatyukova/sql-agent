# Development harness state

This directory stores small, committed coordination artifacts for long or interrupted coding tasks.

- `workboard.json` is the machine-readable current task state.
- `checkpoints/` contains resumable handoffs with verified checks.

Cursor Plan Mode owns implementation plans under `.cursor/plans/`. The workboard's `active_plan` field points to the current Cursor plan.

This is coordination metadata, not application runtime state.
