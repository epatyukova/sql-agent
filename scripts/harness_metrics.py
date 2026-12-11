"""Aggregate redacted harness artifacts, GitHub PR/CI timings, thresholds, and incident feedback.

Starts in reporting-only mode by default. Optional threshold enforcement only
activates when ``--check-thresholds`` and ``--thresholds`` are explicitly passed
and at least ``min_runs`` historical artifacts exist.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from harness_telemetry import DEFAULT_ARTIFACT_DIR, calculate_pass_rate

DEFAULT_HARNESS_CASES_PATH = Path(__file__).resolve().parent.parent / "evals" / "harness_cases.json"
CI_WORKFLOW_FILE = "ci.yml"
CI_WORKFLOW_PATH = f".github/workflows/{CI_WORKFLOW_FILE}"
REDACTED_VALUE = "[REDACTED]"


@dataclass(frozen=True)
class ThresholdPolicy:
    min_runs: int = 10
    min_evaluation_pass_rate: float | None = None
    min_first_pass_ci_success_rate: float | None = None
    max_p95_duration_ms: dict[str, int] | None = None
    max_review_errors: int | None = None
    max_secret_redaction_failures: int | None = None


def _parse_iso_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _percentile(values: Sequence[int | float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * pct) - 1)
    return round(float(ordered[index]), 2)


def load_harness_events(artifact_dir: Path) -> list[dict[str, Any]]:
    if not artifact_dir.is_dir():
        return []
    events: list[dict[str, Any]] = []
    for path in sorted(artifact_dir.glob("harness-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and data.get("schema_version") == 1:
            events.append(data)
    return events


def summarize_harness_events(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    total_runs = len(events)
    passed_runs = sum(1 for e in events if e.get("status") == "passed")
    failed_runs = sum(1 for e in events if e.get("status") == "failed")
    blocked_runs = sum(1 for e in events if e.get("status") == "blocked")

    durations_by_stage: dict[str, list[int]] = defaultdict(list)
    tests_total = 0
    tests_passed = 0
    has_test_counts = False
    review_errors_total = 0
    review_warnings_total = 0
    secret_redaction_failures = 0
    input_tokens_total = 0
    output_tokens_total = 0
    has_tokens = False
    cost_total = 0.0
    has_cost = False

    ci_by_commit: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for event in events:
        stage = str(event.get("stage", "unknown"))
        duration = event.get("duration_ms")
        if isinstance(duration, int):
            durations_by_stage[stage].append(duration)

        t_total = event.get("tests_total")
        t_passed = event.get("tests_passed")
        if isinstance(t_total, int) and isinstance(t_passed, int) and t_total > 0:
            tests_total += t_total
            tests_passed += t_passed
            has_test_counts = True

        r_errors = event.get("review_errors")
        if isinstance(r_errors, int):
            review_errors_total += r_errors
        r_warnings = event.get("review_warnings")
        if isinstance(r_warnings, int):
            review_warnings_total += r_warnings

        if isinstance(event.get("input_tokens"), int):
            input_tokens_total += int(event["input_tokens"])
            has_tokens = True
        if isinstance(event.get("output_tokens"), int):
            output_tokens_total += int(event["output_tokens"])
            has_tokens = True
        if isinstance(event.get("estimated_cost_usd"), (int, float)):
            cost_total += float(event["estimated_cost_usd"])
            has_cost = True

        if any(value == REDACTED_VALUE for value in event.values()):
            secret_redaction_failures += 1

        if stage == "ci" and isinstance(event.get("commit"), str):
            key = (str(event.get("branch") or ""), str(event["commit"]))
            ci_by_commit[key].append(event)

    first_pass_ci_success_rate: float | None = None
    if ci_by_commit:
        first_passes = 0
        for group in ci_by_commit.values():
            ordered = sorted(group, key=lambda e: str(e.get("started_at") or ""))
            if ordered[0].get("status") == "passed":
                first_passes += 1
        first_pass_ci_success_rate = round(first_passes / len(ci_by_commit), 4)

    duration_summary = {
        stage: {
            "count": len(vals),
            "median_ms": round(float(statistics.median(vals)), 2),
            "p95_ms": _percentile(vals, 0.95),
            "max_ms": max(vals),
        }
        for stage, vals in sorted(durations_by_stage.items())
    }

    return {
        "total_runs": total_runs,
        "passed_runs": passed_runs,
        "failed_runs": failed_runs,
        "blocked_runs": blocked_runs,
        "first_pass_ci_success_rate": first_pass_ci_success_rate,
        "evaluation_pass_rate": (
            calculate_pass_rate(tests_passed, tests_total) if has_test_counts else None
        ),
        "duration_ms_by_stage": duration_summary,
        "review_errors_total": review_errors_total,
        "review_warnings_total": review_warnings_total,
        "secret_redaction_failures": secret_redaction_failures,
        "total_input_tokens": input_tokens_total if has_tokens else None,
        "total_output_tokens": output_tokens_total if has_tokens else None,
        "total_estimated_cost_usd": round(cost_total, 6) if has_cost else None,
    }


def summarize_github_workflow_metrics(
    pull_requests: Sequence[Mapping[str, Any]],
    workflow_runs: Sequence[Mapping[str, Any]],
    *,
    workflow_path: str | None = None,
) -> dict[str, Any]:
    """Compute first-pass CI success rate and PR review/merge/CI latency medians.

    When ``workflow_path`` is set, only runs of that workflow count, so unrelated
    workflows on the same commit do not decide whether CI passed first time.
    """
    runs_by_sha: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for run in workflow_runs:
        if workflow_path is not None and run.get("path") != workflow_path:
            continue
        sha = run.get("head_sha")
        if isinstance(sha, str) and sha and run.get("status") == "completed":
            runs_by_sha[sha].append(run)

    first_pass_rate: float | None = None
    if runs_by_sha:
        first_green = 0
        for runs in runs_by_sha.values():
            ordered = sorted(runs, key=lambda r: str(r.get("created_at") or ""))
            if ordered[0].get("conclusion") == "success":
                first_green += 1
        first_pass_rate = round(first_green / len(runs_by_sha), 4)

    time_to_green_min: list[float] = []
    time_to_review_min: list[float] = []
    time_to_merge_min: list[float] = []

    for pr in pull_requests:
        created = _parse_iso_timestamp(pr.get("created_at"))
        if created is None:
            continue

        merged = _parse_iso_timestamp(pr.get("merged_at"))
        if merged is not None and merged >= created:
            time_to_merge_min.append((merged - created).total_seconds() / 60.0)

        first_review = _parse_iso_timestamp(pr.get("first_review_at"))
        if first_review is not None and first_review >= created:
            time_to_review_min.append((first_review - created).total_seconds() / 60.0)

        head_sha = pr.get("head_sha")
        if isinstance(head_sha, str) and head_sha in runs_by_sha:
            green_times = [
                ts
                for run in runs_by_sha[head_sha]
                if run.get("conclusion") == "success"
                and (ts := _parse_iso_timestamp(run.get("updated_at"))) is not None
                and ts >= created
            ]
            if green_times:
                earliest = min(green_times)
                time_to_green_min.append((earliest - created).total_seconds() / 60.0)

    return {
        "commits_evaluated": len(runs_by_sha),
        "pull_requests_evaluated": len(pull_requests),
        "first_pass_ci_success_rate": first_pass_rate,
        "median_time_to_first_green_ci_minutes": (
            round(float(statistics.median(time_to_green_min)), 2) if time_to_green_min else None
        ),
        "median_time_to_first_review_minutes": (
            round(float(statistics.median(time_to_review_min)), 2) if time_to_review_min else None
        ),
        "median_time_to_merge_minutes": (
            round(float(statistics.median(time_to_merge_min)), 2) if time_to_merge_min else None
        ),
    }


def _github_get_json(url: str, token: str) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_github_metrics(repo: str, token: str | None) -> dict[str, Any] | None:
    """Best-effort GitHub REST API fetch for scheduled/manual historical reporting."""
    if not repo or not token:
        return None
    try:
        raw_prs = _github_get_json(
            f"https://api.github.com/repos/{repo}/pulls?state=all&per_page=20",
            token,
        )
        raw_runs = _github_get_json(
            f"https://api.github.com/repos/{repo}/actions/workflows/{CI_WORKFLOW_FILE}/runs?per_page=50",
            token,
        )
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None

    prs: list[dict[str, Any]] = []
    for pr in raw_prs if isinstance(raw_prs, list) else []:
        if not isinstance(pr, dict):
            continue
        first_review_at: str | None = None
        pr_number = pr.get("number")
        if isinstance(pr_number, int):
            with suppress(urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
                reviews = _github_get_json(
                    f"https://api.github.com/repos/{repo}/pulls/{pr_number}/reviews?per_page=10",
                    token,
                )
                submitted = [
                    str(r["submitted_at"])
                    for r in (reviews if isinstance(reviews, list) else [])
                    if isinstance(r, dict) and isinstance(r.get("submitted_at"), str)
                ]
                if submitted:
                    first_review_at = min(submitted)
        head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        prs.append(
            {
                "number": pr_number,
                "created_at": pr.get("created_at"),
                "merged_at": pr.get("merged_at"),
                "first_review_at": first_review_at,
                "head_sha": head.get("sha") if isinstance(head, dict) else None,
            }
        )

    runs_list = raw_runs.get("workflow_runs", []) if isinstance(raw_runs, dict) else []
    workflow_runs = [r for r in runs_list if isinstance(r, dict)]
    return summarize_github_workflow_metrics(prs, workflow_runs, workflow_path=CI_WORKFLOW_PATH)


def load_threshold_policy(path: Path) -> ThresholdPolicy:
    data = json.loads(path.read_text(encoding="utf-8"))
    raw_durations = data.get("max_p95_duration_ms")
    max_durations = (
        {str(k): int(v) for k, v in raw_durations.items()}
        if isinstance(raw_durations, dict)
        else None
    )
    return ThresholdPolicy(
        min_runs=int(data.get("min_runs", 10)),
        min_evaluation_pass_rate=(
            float(data["min_evaluation_pass_rate"])
            if data.get("min_evaluation_pass_rate") is not None
            else None
        ),
        min_first_pass_ci_success_rate=(
            float(data["min_first_pass_ci_success_rate"])
            if data.get("min_first_pass_ci_success_rate") is not None
            else None
        ),
        max_p95_duration_ms=max_durations,
        max_review_errors=(
            int(data["max_review_errors"]) if data.get("max_review_errors") is not None else None
        ),
        max_secret_redaction_failures=(
            int(data["max_secret_redaction_failures"])
            if data.get("max_secret_redaction_failures") is not None
            else None
        ),
    )


def evaluate_thresholds(
    summary: Mapping[str, Any],
    policy: ThresholdPolicy,
) -> dict[str, Any]:
    """Evaluate thresholds only once at least ``policy.min_runs`` runs exist."""
    total_runs = int(summary.get("total_runs", 0))
    if total_runs < policy.min_runs:
        return {
            "enforced": False,
            "reason": f"insufficient_history ({total_runs} < {policy.min_runs})",
            "violations": [],
        }

    violations: list[str] = []

    eval_rate = summary.get("evaluation_pass_rate")
    if (
        policy.min_evaluation_pass_rate is not None
        and isinstance(eval_rate, (int, float))
        and eval_rate < policy.min_evaluation_pass_rate
    ):
        violations.append(
            f"evaluation_pass_rate {eval_rate:.4f} < {policy.min_evaluation_pass_rate:.4f}"
        )

    ci_rate = summary.get("first_pass_ci_success_rate")
    if (
        policy.min_first_pass_ci_success_rate is not None
        and isinstance(ci_rate, (int, float))
        and ci_rate < policy.min_first_pass_ci_success_rate
    ):
        violations.append(
            f"first_pass_ci_success_rate {ci_rate:.4f} < "
            f"{policy.min_first_pass_ci_success_rate:.4f}"
        )

    if policy.max_p95_duration_ms:
        durations = summary.get("duration_ms_by_stage", {})
        if isinstance(durations, Mapping):
            for stage, limit_ms in policy.max_p95_duration_ms.items():
                stage_stats = durations.get(stage)
                if isinstance(stage_stats, Mapping):
                    p95 = stage_stats.get("p95_ms")
                    if isinstance(p95, (int, float)) and p95 > limit_ms:
                        violations.append(f"stage {stage} p95_ms {p95} > {limit_ms}")

    review_errors = summary.get("review_errors_total")
    if (
        policy.max_review_errors is not None
        and isinstance(review_errors, int)
        and review_errors > policy.max_review_errors
    ):
        violations.append(f"review_errors_total {review_errors} > {policy.max_review_errors}")

    redaction_failures = summary.get("secret_redaction_failures")
    if (
        policy.max_secret_redaction_failures is not None
        and isinstance(redaction_failures, int)
        and redaction_failures > policy.max_secret_redaction_failures
    ):
        violations.append(
            f"secret_redaction_failures {redaction_failures} > "
            f"{policy.max_secret_redaction_failures}"
        )

    return {
        "enforced": True,
        "reason": "baseline_ready",
        "violations": violations,
    }


def summarize_incident_feedback(cases_path: Path = DEFAULT_HARNESS_CASES_PATH) -> dict[str, Any]:
    """Track time from incident report to permanent regression case in evals/harness_cases.json."""
    if not cases_path.is_file():
        return {
            "total_cases": 0,
            "incident_regression_count": 0,
            "median_time_to_regression_hours": None,
            "incidents": [],
        }

    raw_cases = json.loads(cases_path.read_text(encoding="utf-8"))
    cases = [c for c in raw_cases if isinstance(c, dict)] if isinstance(raw_cases, list) else []

    incidents: list[dict[str, Any]] = []
    hours_list: list[float] = []
    for case in cases:
        incident_id = case.get("incident_id")
        if not isinstance(incident_id, str) or not incident_id:
            continue
        reported = _parse_iso_timestamp(case.get("reported_at"))
        added = _parse_iso_timestamp(case.get("regression_added_at"))
        elapsed_hours: float | None = None
        if reported is not None and added is not None and added >= reported:
            elapsed_hours = round((added - reported).total_seconds() / 3600.0, 2)
            hours_list.append(elapsed_hours)
        incidents.append(
            {
                "case_id": str(case.get("id", "")),
                "incident_id": incident_id,
                "time_to_regression_hours": elapsed_hours,
            }
        )

    return {
        "total_cases": len(cases),
        "incident_regression_count": len(incidents),
        "median_time_to_regression_hours": (
            round(float(statistics.median(hours_list)), 2) if hours_list else None
        ),
        "incidents": incidents,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-dir", type=Path, default=DEFAULT_ARTIFACT_DIR)
    parser.add_argument("--cases", type=Path, default=DEFAULT_HARNESS_CASES_PATH)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--github-repo", default=os.getenv("GITHUB_REPOSITORY", ""))
    parser.add_argument("--thresholds", type=Path, default=None)
    parser.add_argument("--check-thresholds", action="store_true")
    args = parser.parse_args(argv)

    events = load_harness_events(args.artifacts_dir)
    harness_summary = summarize_harness_events(events)
    github_summary = fetch_github_metrics(args.github_repo, os.getenv("GITHUB_TOKEN"))
    feedback_summary = summarize_incident_feedback(args.cases)

    threshold_result: dict[str, Any] = {
        "enforced": False,
        "reason": "reporting_only",
        "violations": [],
    }
    if args.thresholds is not None and args.thresholds.is_file():
        policy = load_threshold_policy(args.thresholds)
        threshold_result = evaluate_thresholds(harness_summary, policy)

    report = {
        "schema_version": 1,
        "harness_runs": harness_summary,
        "github_metrics": github_summary,
        "incident_feedback": feedback_summary,
        "thresholds": threshold_result,
    }

    rendered = json.dumps(report, indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(f"Harness metrics summary written to {args.output}")
    else:
        print(rendered, end="")

    if args.check_thresholds and threshold_result["enforced"] and threshold_result["violations"]:
        for violation in threshold_result["violations"]:
            print(f"THRESHOLD VIOLATION: {violation}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
