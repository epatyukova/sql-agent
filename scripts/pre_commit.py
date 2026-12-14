"""Run fast, staged-file-only checks for the pre-commit hook."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import suppress

from check_staged import REGULAR_FILE_MODES, StagedEntry, read_staged_blob, staged_entries

RUFF = ["uv", "run", "--locked", "--no-sync", "ruff"]
STOP_MESSAGE = "Pre-commit stopped. Fix the reported issue, stage the fix, and retry the commit."


def run(command: list[str], *, stdin: bytes | None = None) -> int:
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, input=stdin, check=False).returncode


def _staged_python(entries: list[StagedEntry]) -> list[StagedEntry]:
    return [
        entry
        for entry in entries
        if entry.mode in REGULAR_FILE_MODES
        and entry.path.endswith((".py", ".pyi"))
        and not entry.path.startswith("tests/data/")
    ]


def _ruff_staged(entry: StagedEntry) -> int:
    """Check the staged blob through stdin, so unstaged edits cannot hide or cause failures."""
    content = read_staged_blob(entry)
    if content is None:
        print(f"Could not read staged content for {entry.path}.", file=sys.stderr)
        return 1
    stdin_name = f"--stdin-filename={entry.path}"
    for subcommand in (["format", "--check"], ["check"]):
        result = run([*RUFF, *subcommand, stdin_name, "-"], stdin=content)
        if result:
            return result
    return 0


def _record_local_hook_event(
    *,
    started_at: str,
    duration_ms: int,
    exit_code: int,
    files_changed: int,
) -> None:
    """Best-effort local-only hook telemetry (never makes network calls)."""
    if os.getenv("HARNESS_TELEMETRY", "1").strip() == "0":
        return
    with suppress(Exception):
        # Imported lazily so a telemetry problem can never block a commit.
        from harness_telemetry import (
            HarnessRunEvent,
            collect_repo_metadata,
            generate_run_id,
            write_redacted_harness_artifact,
        )

        metadata = collect_repo_metadata()
        event = HarnessRunEvent(
            run_id=generate_run_id(),
            environment=metadata["environment"] or "local",
            stage="hook",
            command="hook pre-commit",
            branch=metadata["branch"],
            commit=metadata["commit"],
            plan=metadata["plan"],
            started_at=started_at,
            duration_ms=max(0, duration_ms),
            status="passed" if exit_code == 0 else "blocked",
            exit_code=exit_code,
            files_changed=files_changed,
        )
        write_redacted_harness_artifact(event)


def _run_checks(entries: list[StagedEntry]) -> int:
    checks = [
        [sys.executable, "scripts/check_staged.py"],
        [sys.executable, "scripts/check_secrets.py", "--staged"],
    ]
    for command in checks:
        result = run(command)
        if result:
            print(STOP_MESSAGE, file=sys.stderr)
            return result

    python_entries = _staged_python(entries)
    if not python_entries:
        print("No staged Python files; skipping Ruff checks.")
    for entry in python_entries:
        result = _ruff_staged(entry)
        if result:
            print(STOP_MESSAGE, file=sys.stderr)
            return result
    return 0


def main() -> int:
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    start_monotonic = time.monotonic()
    entries = staged_entries()
    exit_code = _run_checks(entries)

    _record_local_hook_event(
        started_at=started_at,
        duration_ms=int((time.monotonic() - start_monotonic) * 1000),
        exit_code=exit_code,
        files_changed=len(entries),
    )
    if exit_code == 0:
        print("Pre-commit checks passed.")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
