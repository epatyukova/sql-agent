"""Validate staged paths before a commit."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

FORBIDDEN_NAMES = {
    ".coverage",
    ".DS_Store",
    "coverage.xml",
}
FORBIDDEN_SUFFIXES = (
    ".backup",
    ".bak",
    ".dump",
    ".dump.gz",
    ".pyc",
    ".pyo",
    ".sql.gz",
)
FORBIDDEN_PARTS = {
    ".mutmut-cache",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "artifacts",
    "build",
    "dist",
    "htmlcov",
}


def staged_files() -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        check=True,
        capture_output=True,
    )
    return [path for path in result.stdout.decode().split("\0") if path]


def validate(paths: list[str]) -> list[str]:
    findings: list[str] = []
    for raw_path in paths:
        path = Path(raw_path)
        if path.is_absolute() or ".." in path.parts:
            findings.append(f"{raw_path}: unsafe staged path")
            continue
        if path.name == ".env" or (path.name.startswith(".env.") and path.name != ".env.example"):
            findings.append(f"{raw_path}: environment files must not be committed")
        if path.name in FORBIDDEN_NAMES:
            findings.append(f"{raw_path}: generated or OS artifact")
        if path.name.endswith(FORBIDDEN_SUFFIXES) or any(
            part in FORBIDDEN_PARTS for part in path.parts
        ):
            findings.append(f"{raw_path}: generated artifact or database dump")
    return findings


def main() -> int:
    paths = staged_files()
    findings = validate(paths)
    if findings:
        for finding in findings:
            print(f"STAGED CHECK FAILED: {finding}", file=sys.stderr)
        print("Remove the file from the index with: git restore --staged <path>", file=sys.stderr)
        return 1
    print(f"Staged-file check passed ({len(paths)} path(s)).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
