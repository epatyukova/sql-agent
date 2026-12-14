"""Validate staged paths before a commit."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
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
    ".swp",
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
REGULAR_FILE_MODES = {"100644", "100755"}
SUBMODULE_MODE = "160000"


@dataclass(frozen=True)
class StagedEntry:
    path: str
    mode: str
    blob: str


def staged_entries(root: Path | None = None) -> list[StagedEntry]:
    """Return added, copied, modified, and type-changed entries from the active git index."""
    result = subprocess.run(
        [
            "git",
            "diff",
            "--cached",
            "--raw",
            "-z",
            "--no-abbrev",
            "--no-renames",
            "--diff-filter=ACMT",
        ],
        cwd=root,
        check=True,
        capture_output=True,
    )
    parts = result.stdout.split(b"\0")
    entries: list[StagedEntry] = []
    for index in range(0, len(parts) - 1, 2):
        meta, raw_path = parts[index].decode("ascii", errors="replace"), parts[index + 1]
        fields = meta.lstrip(":").split()
        if len(fields) != 5 or not raw_path:
            continue
        _, new_mode, _, new_blob, _ = fields
        entries.append(StagedEntry(os.fsdecode(raw_path), new_mode, new_blob))
    return entries


def staged_files(root: Path | None = None) -> list[str]:
    return [entry.path for entry in staged_entries(root)]


def read_staged_blob(entry: StagedEntry, root: Path | None = None) -> bytes | None:
    result = subprocess.run(
        ["git", "cat-file", "blob", entry.blob],
        cwd=root,
        check=False,
        capture_output=True,
    )
    return result.stdout if result.returncode == 0 else None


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
