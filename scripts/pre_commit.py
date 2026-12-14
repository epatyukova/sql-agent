"""Run fast, staged-file-only checks for the pre-commit hook."""

from __future__ import annotations

import subprocess
import sys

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


def main() -> int:
    entries = staged_entries()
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
    print("Pre-commit checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
