"""Run fast, staged-file-only checks for the pre-commit hook."""

from __future__ import annotations

import subprocess
import sys

from check_staged import staged_files


def run(command: list[str]) -> int:
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, check=False).returncode


def main() -> int:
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

    for command in checks:
        result = run(command)
        if result:
            print(
                "Pre-commit stopped. Fix the reported issue, stage the fix, and retry the commit.",
                file=sys.stderr,
            )
            return result
    print("Pre-commit checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
