"""Wrap selected coding-harness commands with redacted performance/quality telemetry.

Guarantees:
- Never scrapes arbitrary command stdout/stderr.
- Never changes the wrapped command's exit code if artifact persistence or
  telemetry reporting fails.
- Respects ``HARNESS_TELEMETRY=0`` to bypass telemetry cleanly.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from harness_telemetry import (
    ALLOWED_COMMANDS,
    ALLOWED_STAGES,
    CI_ARTIFACT_FIELDS,
    LOCAL_ARTIFACT_FIELDS,
    HarnessRunEvent,
    HarnessTelemetry,
    collect_diff_stats,
    collect_repo_metadata,
    generate_run_id,
    parse_evaluation_live_json,
    parse_junit_xml,
    parse_review_summary_json,
    utc_now_iso,
    write_redacted_harness_artifact,
)


def _execute_command(cmd: Sequence[str]) -> int:
    return subprocess.run(list(cmd), check=False).returncode


def run_instrumented(
    *,
    stage: str,
    command_name: str,
    cmd: Sequence[str],
    junit_xml: Path | None = None,
    eval_report: Path | None = None,
    review_summary: Path | None = None,
    diff_base: str | None = None,
    diff_head: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    attempt: int | None = None,
    artifact_dir: Path | None = None,
    no_langfuse: bool = False,
    telemetry: HarnessTelemetry | None = None,
    repo_root: Path | None = None,
) -> int:
    """Execute ``cmd`` and emit a redacted harness event without altering exit code."""
    if os.getenv("HARNESS_TELEMETRY", "1").strip() == "0":
        return _execute_command(cmd)

    run_id = generate_run_id()
    started_at = utc_now_iso()
    start_monotonic = time.monotonic()
    exit_code = _execute_command(cmd)
    duration_ms = max(0, int((time.monotonic() - start_monotonic) * 1000))

    try:
        metadata = collect_repo_metadata(repo_root)
        environment = metadata["environment"] or "local"
        files_changed, diff_insertions, diff_deletions = collect_diff_stats(
            repo_root,
            base_ref=diff_base,
            head_ref=diff_head,
        )

        tests_total: int | None = None
        tests_passed: int | None = None
        tests_failed: int | None = None
        if junit_xml is not None:
            parsed_junit = parse_junit_xml(junit_xml)
            if parsed_junit is not None:
                tests_total, tests_passed, tests_failed = parsed_junit
        elif eval_report is not None:
            parsed_eval = parse_evaluation_live_json(eval_report)
            if parsed_eval is not None:
                tests_total, tests_passed, tests_failed = parsed_eval

        review_errors: int | None = None
        review_warnings: int | None = None
        if review_summary is not None:
            parsed_review = parse_review_summary_json(review_summary)
            if parsed_review is not None:
                review_errors, review_warnings = parsed_review

        if stage == "hook":
            status = "passed" if exit_code == 0 else "blocked"
        else:
            status = "passed" if exit_code == 0 else "failed"

        event = HarnessRunEvent(
            run_id=run_id,
            session_id=os.getenv("HARNESS_SESSION_ID") or os.getenv("GITHUB_RUN_ID"),
            environment=environment,
            stage=stage,
            command=command_name,
            provider=provider or os.getenv("HARNESS_PROVIDER"),
            model=model or os.getenv("HARNESS_MODEL"),
            branch=metadata["branch"],
            commit=metadata["commit"],
            plan=metadata["plan"],
            started_at=started_at,
            duration_ms=duration_ms,
            status=status,
            exit_code=exit_code,
            attempt=attempt,
            files_changed=files_changed,
            diff_insertions=diff_insertions,
            diff_deletions=diff_deletions,
            tests_total=tests_total,
            tests_passed=tests_passed,
            tests_failed=tests_failed,
            review_errors=review_errors,
            review_warnings=review_warnings,
        )

        allowed_fields = CI_ARTIFACT_FIELDS if environment == "ci" else LOCAL_ARTIFACT_FIELDS
        _, redacted = write_redacted_harness_artifact(
            event,
            artifact_dir=artifact_dir,
            allowed_fields=allowed_fields,
        )

        if not no_langfuse and stage != "hook" and not redacted:
            reporter = telemetry if telemetry is not None else HarnessTelemetry()
            reporter.record_run(event)
    except Exception:
        # Telemetry or artifact errors must never alter the wrapped command exit code.
        return exit_code

    return exit_code


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", required=True, choices=sorted(ALLOWED_STAGES))
    parser.add_argument(
        "--command", dest="command_name", required=True, choices=sorted(ALLOWED_COMMANDS)
    )
    parser.add_argument("--junit-xml", type=Path, default=None)
    parser.add_argument("--eval-report", type=Path, default=None)
    parser.add_argument("--review-summary", type=Path, default=None)
    parser.add_argument("--diff-base", default=None)
    parser.add_argument("--diff-head", default=None)
    parser.add_argument("--provider", default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--attempt", type=int, default=None)
    parser.add_argument("--artifact-dir", type=Path, default=None)
    parser.add_argument("--no-langfuse", action="store_true")
    parser.add_argument("cmd", nargs=argparse.REMAINDER)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args: Any = parser.parse_args(argv)
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        parser.error("A wrapped command is required after `--`.")

    return run_instrumented(
        stage=args.stage,
        command_name=args.command_name,
        cmd=cmd,
        junit_xml=args.junit_xml,
        eval_report=args.eval_report,
        review_summary=args.review_summary,
        diff_base=args.diff_base,
        diff_head=args.diff_head,
        provider=args.provider,
        model=args.model,
        attempt=args.attempt,
        artifact_dir=args.artifact_dir,
        no_langfuse=args.no_langfuse,
    )


if __name__ == "__main__":
    sys.exit(main())
