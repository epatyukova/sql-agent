"""Wrap selected coding-harness commands with redacted performance/quality telemetry.

Guarantees:
- Never scrapes arbitrary command stdout/stderr.
- Never changes the wrapped command's exit code if artifact persistence or
  telemetry reporting fails.
- Respects ``HARNESS_TELEMETRY=0`` to bypass telemetry cleanly.
- Still runs the wrapped command if the telemetry module cannot be imported or
  the wrapper's own options are invalid, and records nothing under ``make -n``.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

try:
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

    TELEMETRY_IMPORT_OK = True
except Exception:  # A broken telemetry module must never block the wrapped command.
    TELEMETRY_IMPORT_OK = False


def _execute_command(cmd: Sequence[str]) -> int:
    """Run ``cmd`` and return a shell-style exit status (128 + N for signal N)."""
    try:
        returncode = subprocess.run(list(cmd), check=False).returncode
    except KeyboardInterrupt:
        return 128 + signal.SIGINT
    except OSError as exc:
        print(f"harness_run: cannot run {cmd[0]!r}: {exc}", file=sys.stderr)
        return 127
    return 128 - returncode if returncode < 0 else returncode


def _make_dry_run() -> bool:
    """True under ``make -n``, where GNU make still runs recipe lines that use $(MAKE)."""
    flags = os.getenv("MAKEFLAGS", "").split()
    return bool(flags) and not flags[0].startswith("-") and "=" not in flags[0] and "n" in flags[0]


def _telemetry_disabled() -> bool:
    return os.getenv("HARNESS_TELEMETRY", "1").strip() == "0"


def _running_under_pytest() -> bool:
    """True while pytest is executing a test, including harness_run.main() calls."""
    return bool(os.getenv("PYTEST_CURRENT_TEST"))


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
    if not TELEMETRY_IMPORT_OK or _telemetry_disabled() or _make_dry_run():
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
            # Injected fakes stay available to unit tests. Ambient credentials must
            # not construct a live client while pytest is running.
            if telemetry is not None:
                telemetry.record_run(event)
            elif not _running_under_pytest():
                HarnessTelemetry().record_run(event)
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" not in raw or raw.index("--") == len(raw) - 1:
        print("harness_run: a wrapped command is required after `--`.", file=sys.stderr)
        return 2
    split = raw.index("--")
    options, cmd = raw[:split], raw[split + 1 :]

    if not TELEMETRY_IMPORT_OK or _telemetry_disabled() or _make_dry_run():
        return _execute_command(cmd)
    try:
        args: Any = _build_parser().parse_args(options)
    except SystemExit:
        print("harness_run: invalid wrapper options; running without telemetry.", file=sys.stderr)
        return _execute_command(cmd)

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
