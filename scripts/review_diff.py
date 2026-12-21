"""Review changed lines for high-value SQL-agent risks.

This is intentionally a deterministic, read-only reviewer. It complements
CodeQL and human review; it never edits files or attempts to merge a PR.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from check_secrets import SECRET_PATTERNS


@dataclass(frozen=True)
class Finding:
    severity: str
    path: str
    line: str
    message: str


HIGH_RISK_SQL = re.compile(
    r"\b(?:"
    r"INSERT\s+INTO"
    r"|UPDATE\s+[A-Za-z_\"`][A-Za-z0-9_.\"`]*\s+SET"
    r"|DELETE\s+FROM"
    r"|DROP\s+(?:TABLE|SCHEMA|DATABASE|INDEX|VIEW|ROLE|USER|FUNCTION|PROCEDURE|TRIGGER)"
    r"|ALTER\s+(?:TABLE|SCHEMA|DATABASE|INDEX|VIEW|ROLE|USER|SYSTEM)"
    r"|CREATE\s+(?:OR\s+REPLACE\s+)?(?:TEMP(?:ORARY)?\s+)?(?:MATERIALIZED\s+)?"
    r"(?:TABLE|SCHEMA|DATABASE|INDEX|VIEW|ROLE|USER|FUNCTION|PROCEDURE|TRIGGER|EXTENSION)"
    r"|GRANT\s+(?:ALL|SELECT|INSERT|UPDATE|DELETE|USAGE|CREATE|EXECUTE|PRIVILEGES)"
    r"|REVOKE\s+(?:ALL|SELECT|INSERT|UPDATE|DELETE|USAGE|CREATE|EXECUTE|PRIVILEGES)"
    r"|FOR\s+(?:UPDATE|NO\s+KEY\s+UPDATE|SHARE|KEY\s+SHARE)"
    r")\b"
    # Upper-case only, so prose such as "call helper()" or "truncate output" stays clean.
    r"|(?-i:\bCALL\s+[A-Za-z_][A-Za-z0-9_.]*\s*\()"
    r"|(?-i:\bDO\s+(?:LANGUAGE\s+\w+\s+)?\$)"
    r"|(?-i:\bTRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?[A-Za-z_\"])",
    re.IGNORECASE,
)
UNSAFE_SQL_INTERPOLATION = re.compile(
    r"\.(?:execute|executemany)\s*\(.*(?:f['\"]|\.format\s*\(|%\s*\()",
    re.IGNORECASE,
)
F_STRING_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
INT_CAST = re.compile(r"\s*int\([^()]*\)\s*")
LANGFUSE_IMPORT = re.compile(
    r"^\s*(?:from\s+langfuse(?:\.[A-Za-z0-9_]+)*\s+import\b|import\s+langfuse\b)"
)
ALLOWED_LANGFUSE_MODULES = {
    "scripts/harness_telemetry.py",
    "src/sql_agent/telemetry.py",
}
READ_ONLY_POLICY_MODULE = "src/sql_agent/validation.py"
SQL_SOURCE_SUFFIXES = (".py", ".sql")
# Ignore repository-controlled diff drivers and attributes so every change is scanned as text.
_RAW_DIFF = ["-c", "core.quotePath=false", "diff", "--no-ext-diff", "--no-textconv", "--text"]


def _git(args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], check=False, capture_output=True)


def changed_files(base: str, head: str) -> dict[str, str]:
    """Return every changed path mapped to its status letter (A, C, D, M, T)."""
    result = _git([*_RAW_DIFF, "--name-status", "-z", "--no-renames", f"{base}...{head}"])
    if result.returncode != 0:
        raise RuntimeError(f"git diff failed: {result.stderr.decode(errors='replace').strip()}")
    parts = result.stdout.split(b"\0")
    statuses: dict[str, str] = {}
    for index in range(0, len(parts) - 1, 2):
        status, raw_path = parts[index], parts[index + 1]
        if status and raw_path:
            statuses[os.fsdecode(raw_path)] = status.decode("ascii", errors="replace")[:1]
    return statuses


def changed_lines(
    base: str,
    head: str,
    statuses: Mapping[str, str],
) -> tuple[list[tuple[str, str]], list[str]]:
    """Return added lines per path, plus paths whose changes could not be scanned."""
    additions: list[tuple[str, str]] = []
    unscannable: list[str] = []
    for path, status in statuses.items():
        if status == "D":
            continue
        result = _git(
            [
                *_RAW_DIFF,
                "--unified=0",
                "--no-renames",
                f"{base}...{head}",
                "--",
                f":(literal){path}",
            ]
        )
        if result.returncode != 0:
            unscannable.append(path)
            continue
        in_hunk = False
        for raw_line in result.stdout.decode("utf-8", errors="replace").splitlines():
            if raw_line.startswith("@@"):
                in_hunk = True
            elif in_hunk and raw_line.startswith("+"):
                additions.append((path, raw_line[1:]))
    return additions, unscannable


def _is_comment(path: str, stripped: str) -> bool:
    return stripped.startswith("--" if path.endswith(".sql") else "#")


def _only_integer_placeholders(line: str) -> bool:
    placeholders = F_STRING_PLACEHOLDER.findall(line)
    return bool(placeholders) and all(INT_CAST.fullmatch(p) for p in placeholders)


def _normalize_statuses(changed_paths: Mapping[str, str] | Iterable[str] | None) -> dict[str, str]:
    if changed_paths is None:
        return {}
    if isinstance(changed_paths, Mapping):
        return dict(changed_paths)
    return {path: "M" for path in changed_paths}


def review(
    additions: list[tuple[str, str]],
    *,
    changed_paths: Mapping[str, str] | Iterable[str] | None = None,
) -> list[Finding]:
    findings: list[Finding] = []
    statuses = _normalize_statuses(changed_paths)
    for path, _ in additions:
        statuses.setdefault(path, "M")
    production_changed = any(path.startswith("src/") for path in statuses)
    tests_changed = any(
        (path.startswith("tests/") or path.startswith("evals/")) and status != "D"
        for path, status in statuses.items()
    )

    for path, line in additions:
        has_secret = any(pattern.search(line) for _, pattern in SECRET_PATTERNS)
        # Never echo a line that contains a credential, whichever rule matched it.
        shown = "" if has_secret else line.strip()
        if has_secret:
            findings.append(Finding("error", path, "", "possible hardcoded secret"))
        if (
            path.startswith("src/")
            and path.endswith(SQL_SOURCE_SUFFIXES)
            and path != READ_ONLY_POLICY_MODULE
            and not _is_comment(path, line.lstrip())
        ):
            if HIGH_RISK_SQL.search(line):
                findings.append(
                    Finding(
                        "error",
                        path,
                        shown,
                        "write or administrative SQL keyword reached production code; "
                        "confirm read-only enforcement",
                    )
                )
            if (
                path.endswith(".py")
                and UNSAFE_SQL_INTERPOLATION.search(line)
                and not _only_integer_placeholders(line)
            ):
                findings.append(
                    Finding(
                        "error",
                        path,
                        shown,
                        "SQL appears to be interpolated before execution",
                    )
                )
        if (
            path.endswith(".py")
            and LANGFUSE_IMPORT.search(line)
            and path not in ALLOWED_LANGFUSE_MODULES
            and not path.startswith("tests/")
        ):
            findings.append(
                Finding(
                    "error",
                    path,
                    shown,
                    "Langfuse must be accessed through the resilient telemetry adapter",
                )
            )
    if READ_ONLY_POLICY_MODULE in statuses:
        findings.append(
            Finding(
                "warning",
                READ_ONLY_POLICY_MODULE,
                "",
                "read-only SQL enforcement changed; requires an explicit SQL-safety review",
            )
        )
    if production_changed and not tests_changed:
        findings.append(
            Finding(
                "warning",
                "(diff)",
                "",
                "production code changed without a test or evaluation change",
            )
        )
    return findings


def write_summary_json(path: Path, findings: list[Finding]) -> None:
    """Write finding counts only; a write failure must not change the review verdict."""
    errors = sum(finding.severity == "error" for finding in findings)
    summary = {
        "review_errors": errors,
        "review_warnings": len(findings) - errors,
        "findings_total": len(findings),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"Warning: could not write review summary to {path}: {exc}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=None,
        help="Optional path to write a redacted JSON finding count summary.",
    )
    args = parser.parse_args()

    statuses = changed_files(args.base, args.head)
    additions, unscannable = changed_lines(args.base, args.head, statuses)
    findings = review(additions, changed_paths=statuses)
    findings.extend(
        Finding("error", path, "", "changed file could not be scanned") for path in unscannable
    )
    if args.summary_json is not None:
        write_summary_json(args.summary_json, findings)
    if not findings:
        print("Project PR review passed: no high-risk findings in changed lines.")
        return 0

    for finding in findings:
        location = f"{finding.path}: {finding.line}" if finding.line else finding.path
        print(f"[{finding.severity.upper()}] {location} — {finding.message}")
    errors = sum(finding.severity == "error" for finding in findings)
    warnings = len(findings) - errors
    print(f"Review summary: {errors} error(s), {warnings} warning(s).")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
