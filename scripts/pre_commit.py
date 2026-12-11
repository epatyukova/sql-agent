"""Run fast, staged-file-only checks for the pre-commit hook."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import suppress

from check_staged import staged_files


def run(command: list[str]) -> int:
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, check=False).returncode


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


def main() -> int:
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    start_monotonic = time.monotonic()
    paths = staged_files()
    python_paths = [
        path
        for path in paths
        if path.endswith((".py", ".pyi")) and not path.startswith("tests/data/")
    ]

    checks = [
        [sys.executable, "scripts/check_staged.py"],
        [sys.executable, "scripts/check_secrets.py", "--staged"],
    ]
    if python_paths:
        checks.extend(
            [
                ["uv", "run", "--locked", "--no-sync", "ruff", "format", "--check", *python_paths],
                ["uv", "run", "--locked", "--no-sync", "ruff", "check", *python_paths],
            ]
        )
    else:
        print("No staged Python files; skipping Ruff checks.")

    exit_code = 0
    for command in checks:
        result = run(command)
        if result:
            print(
                "Pre-commit stopped. Fix the reported issue, stage the fix, and retry the commit.",
                file=sys.stderr,
            )
            exit_code = result
            break

    duration_ms = int((time.monotonic() - start_monotonic) * 1000)
    _record_local_hook_event(
        started_at=started_at,
        duration_ms=duration_ms,
        exit_code=exit_code,
        files_changed=len(paths),
    )
    if exit_code == 0:
        print("Pre-commit checks passed.")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
