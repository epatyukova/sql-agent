"""Lightweight repository secret scanner for hygiene and integrity checks."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

IGNORED_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "htmlcov",
    "dist",
    "build",
}
IGNORED_FILES = {
    ".env.example",
    "uv.lock",
    ".DS_Store",
}
TEXT_EXTENSIONS = {
    ".py",
    ".toml",
    ".yml",
    ".yaml",
    ".json",
    ".md",
    ".txt",
    ".sql",
    ".sh",
    ".cfg",
    ".ini",
    ".pem",
    ".key",
    "",
}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Langfuse secret key", re.compile(r"sk-lf-[0-9a-fA-F-]{16,}")),
    ("Langfuse public key", re.compile(r"pk-lf-[0-9a-fA-F-]{16,}")),
    ("AWS access key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("OpenAI-style API key", re.compile(r"sk-[A-Za-z0-9]{32,}")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]


def scan_repository(root: Path) -> list[str]:
    findings: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in IGNORED_DIRS for part in path.parts):
            continue
        if path.name in IGNORED_FILES or path.name.startswith(".env"):
            continue
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = path.relative_to(root)
        for line_no, line in enumerate(content.splitlines(), start=1):
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(f"{rel}:{line_no}: potential {label}")
    return findings


def scan_staged(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    findings: list[str] = []
    for raw_path in result.stdout.decode().split("\0"):
        if not raw_path:
            continue
        path = Path(raw_path)
        if path.name in IGNORED_FILES:
            continue
        if path.suffix.lower() not in TEXT_EXTENSIONS and not path.name.startswith(".env"):
            continue
        blob = subprocess.run(
            ["git", "show", f":{raw_path}"],
            cwd=root,
            check=False,
            capture_output=True,
        )
        if blob.returncode != 0:
            continue
        try:
            content = blob.stdout.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(content.splitlines(), start=1):
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(f"{raw_path}:{line_no}: potential {label}")
    return findings


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    findings = scan_staged(root) if "--staged" in sys.argv[1:] else scan_repository(root)
    if findings:
        for finding in findings:
            print(f"SECRET CHECK FAILED: {finding}", file=sys.stderr)
        return 1
    print("Secret scan passed: no hardcoded credentials detected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
