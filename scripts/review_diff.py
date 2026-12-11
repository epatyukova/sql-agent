"""Review changed lines for high-value SQL-agent risks.

This is intentionally a deterministic, read-only reviewer. It complements
CodeQL and human review; it never edits files or attempts to merge a PR.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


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
    r"|DROP\s+(?:TABLE|SCHEMA|DATABASE|INDEX|VIEW|ROLE|USER|FUNCTION|TRIGGER)"
    r"|ALTER\s+(?:TABLE|SCHEMA|DATABASE|INDEX|VIEW|ROLE|USER|SYSTEM)"
    r"|CREATE\s+(?:OR\s+REPLACE\s+)?"
    r"(?:TABLE|SCHEMA|DATABASE|INDEX|VIEW|ROLE|USER|FUNCTION|TRIGGER|EXTENSION)"
    r"|TRUNCATE\s+TABLE"
    r"|GRANT\s+(?:ALL|SELECT|INSERT|UPDATE|DELETE|USAGE|CREATE|EXECUTE|PRIVILEGES)"
    r"|REVOKE\s+(?:ALL|SELECT|INSERT|UPDATE|DELETE|USAGE|CREATE|EXECUTE|PRIVILEGES)"
    r"|FOR\s+(?:UPDATE|NO\s+KEY\s+UPDATE|SHARE|KEY\s+SHARE)"
    r")\b",
    re.IGNORECASE,
)
UNSAFE_SQL_INTERPOLATION = re.compile(
    r"\.(?:execute|executemany)\s*\(.*(?:f['\"]|\.format\s*\(|%\s*\()",
    re.IGNORECASE,
)
SECRET = re.compile(
    r"(?:sk-lf-[0-9a-f-]{16,}|pk-lf-[0-9a-f-]{16,}|AKIA[0-9A-Z]{16}|"
    r"sk-[A-Za-z0-9]{32,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)
LANGFUSE_IMPORT = re.compile(
    r"^\s*(?:from\s+langfuse(?:\.[A-Za-z0-9_]+)*\s+import\b|import\s+langfuse\b)"
)
ALLOWED_LANGFUSE_MODULES = {
    "src/sql_agent/telemetry.py",
}


def changed_files(base: str, head: str) -> set[str]:
    result = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...{head}"],
        check=True,
        capture_output=True,
        text=True,
    )
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def changed_lines(base: str, head: str) -> list[tuple[str, str]]:
    result = subprocess.run(
        ["git", "diff", "--unified=0", f"{base}...{head}"],
        check=True,
        capture_output=True,
        text=True,
    )
    path = ""
    additions: list[tuple[str, str]] = []
    for raw_line in result.stdout.splitlines():
        if raw_line.startswith("+++ b/"):
            path = raw_line.removeprefix("+++ b/")
        elif raw_line.startswith("+") and not raw_line.startswith("+++"):
            additions.append((path, raw_line[1:]))
    return additions


def review(
    additions: list[tuple[str, str]],
    *,
    changed_paths: set[str] | None = None,
) -> list[Finding]:
    findings: list[Finding] = []
    all_paths = set(changed_paths or ()) | {path for path, _ in additions}
    production_changed = any(path.startswith("src/") for path in all_paths)
    tests_changed = any(
        path.startswith("tests/") or path.startswith("evals/") for path in all_paths
    )

    for path, line in additions:
        if SECRET.search(line):
            # Never echo the offending line to stdout/CI logs to avoid leaking credentials.
            findings.append(Finding("error", path, "", "possible hardcoded secret"))
        if path.startswith("src/") and path.endswith(".py"):
            stripped = line.lstrip()
            if path != "src/sql_agent/validation.py" and not stripped.startswith("#"):
                if HIGH_RISK_SQL.search(line):
                    findings.append(
                        Finding(
                            "error",
                            path,
                            line,
                            "write or administrative SQL keyword reached production code; "
                            "confirm read-only enforcement",
                        )
                    )
                if UNSAFE_SQL_INTERPOLATION.search(line):
                    findings.append(
                        Finding(
                            "error",
                            path,
                            line,
                            "SQL appears to be interpolated before execution",
                        )
                    )
            if LANGFUSE_IMPORT.search(line) and path not in ALLOWED_LANGFUSE_MODULES:
                findings.append(
                    Finding(
                        "error",
                        path,
                        line,
                        "Langfuse must be accessed through the resilient telemetry adapter",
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
    errors = sum(finding.severity == "error" for finding in findings)
    warnings = len(findings) - errors
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "review_errors": errors,
        "review_warnings": warnings,
        "findings_total": len(findings),
    }
    path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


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

    additions = changed_lines(args.base, args.head)
    paths = changed_files(args.base, args.head)
    findings = review(additions, changed_paths=paths)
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
