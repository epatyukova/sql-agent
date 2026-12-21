"""Privacy-conscious coding-harness telemetry outside the sql_agent runtime package.

This module owns the schema_version 1 harness-run event contract, strict field and
command allowlists, secret-redaction guards, per-run_id artifact persistence,
structured metric parsers, and optional best-effort Langfuse reporting under the
dedicated ``coding-harness-run`` trace namespace.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from check_secrets import SECRET_PATTERNS

SCHEMA_VERSION = 1
TRACE_NAMESPACE = "coding-harness-run"
DEFAULT_ARTIFACT_DIR = Path("artifacts/harness")
DEFAULT_LANGFUSE_BASE_URL = "https://cloud.langfuse.com"

ALLOWED_ENVIRONMENTS: frozenset[str] = frozenset({"local", "ci"})
ALLOWED_STAGES: frozenset[str] = frozenset({"ci", "evaluate", "review", "test", "hook"})
ALLOWED_STATUSES: frozenset[str] = frozenset({"passed", "failed", "blocked"})
ALLOWED_COMMANDS: frozenset[str] = frozenset(
    {
        "make ci",
        "make evaluate-fast",
        "make evaluate",
        "make review-diff",
        "hook pre-commit",
        "hook pre-push",
    }
)

ALLOWED_EVENT_FIELDS: tuple[str, ...] = (
    "schema_version",
    "run_id",
    "session_id",
    "environment",
    "stage",
    "command",
    "provider",
    "model",
    "branch",
    "commit",
    "plan",
    "started_at",
    "duration_ms",
    "status",
    "exit_code",
    "attempt",
    "input_tokens",
    "output_tokens",
    "estimated_cost_usd",
    "files_changed",
    "diff_insertions",
    "diff_deletions",
    "tests_total",
    "tests_passed",
    "tests_failed",
    "review_errors",
    "review_warnings",
)

LOCAL_ARTIFACT_FIELDS: frozenset[str] = frozenset(ALLOWED_EVENT_FIELDS)
CI_ARTIFACT_FIELDS: frozenset[str] = frozenset(ALLOWED_EVENT_FIELDS)
LANGFUSE_METADATA_FIELDS: frozenset[str] = frozenset(
    {
        "schema_version",
        "run_id",
        "session_id",
        "environment",
        "stage",
        "command",
        "provider",
        "model",
        "branch",
        "commit",
        "plan",
        "started_at",
        "duration_ms",
        "status",
        "exit_code",
        "attempt",
        "input_tokens",
        "output_tokens",
        "estimated_cost_usd",
        "files_changed",
        "diff_insertions",
        "diff_deletions",
        "tests_total",
        "tests_passed",
        "tests_failed",
        "review_errors",
        "review_warnings",
    }
)

_SAFE_RUN_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_INLINE_CREDENTIAL_RE = re.compile(
    r"(?:postgresql|postgres|mysql|redis|https?)://[^/\s:@]+:[^/\s@]+@",
    re.IGNORECASE,
)


class SecretLeakError(ValueError):
    """Raised when a harness telemetry payload contains potential credentials."""


@dataclass(frozen=True)
class HarnessRunEvent:
    run_id: str
    stage: str
    command: str
    environment: str
    started_at: str
    duration_ms: int
    status: str
    exit_code: int
    schema_version: int = SCHEMA_VERSION
    session_id: str | None = None
    provider: str | None = None
    model: str | None = None
    branch: str | None = None
    commit: str | None = None
    plan: str | None = None
    attempt: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    files_changed: int | None = None
    diff_insertions: int | None = None
    diff_deletions: int | None = None
    tests_total: int | None = None
    tests_passed: int | None = None
    tests_failed: int | None = None
    review_errors: int | None = None
    review_warnings: int | None = None


def generate_run_id() -> str:
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"harness-{timestamp}-{uuid.uuid4().hex[:8]}"


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def calculate_pass_rate(tests_passed: int | None, tests_total: int | None) -> float | None:
    """Return pass rate in [0.0, 1.0], or None when test counts are unavailable/zero."""
    if tests_passed is None or tests_total is None or tests_total <= 0:
        return None
    clamped_passed = max(0, min(tests_passed, tests_total))
    return round(clamped_passed / tests_total, 4)


def contains_secret(value: str) -> bool:
    if _INLINE_CREDENTIAL_RE.search(value):
        return True
    return any(pattern.search(value) for _, pattern in SECRET_PATTERNS)


def validate_run_id(run_id: str) -> str:
    if not _SAFE_RUN_ID_RE.match(run_id) or ".." in run_id:
        raise ValueError(f"Unsafe run_id: {run_id!r}")
    return run_id


def redact_payload(
    payload: Mapping[str, Any],
    *,
    allowed_fields: frozenset[str] = LOCAL_ARTIFACT_FIELDS,
) -> dict[str, Any]:
    """Filter arbitrary input to allowlisted fields and redact any matching secrets."""
    redacted: dict[str, Any] = {}
    for field_name in ALLOWED_EVENT_FIELDS:
        if field_name not in allowed_fields or field_name not in payload:
            continue
        value = payload[field_name]
        if isinstance(value, str) and contains_secret(value):
            redacted[field_name] = "[REDACTED]"
        else:
            redacted[field_name] = value
    return redacted


def serialize_event(
    event: HarnessRunEvent,
    *,
    allowed_fields: frozenset[str] = LOCAL_ARTIFACT_FIELDS,
    reject_secrets: bool = True,
) -> dict[str, Any]:
    """Validate and serialize a HarnessRunEvent under strict field/command allowlists."""
    if event.schema_version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema_version: {event.schema_version}")
    validate_run_id(event.run_id)
    if event.environment not in ALLOWED_ENVIRONMENTS:
        raise ValueError(f"Disallowed environment: {event.environment!r}")
    if event.stage not in ALLOWED_STAGES:
        raise ValueError(f"Disallowed stage: {event.stage!r}")
    if event.command not in ALLOWED_COMMANDS:
        raise ValueError(f"Disallowed command: {event.command!r}")
    if event.status not in ALLOWED_STATUSES:
        raise ValueError(f"Disallowed status: {event.status!r}")
    if event.duration_ms < 0:
        raise ValueError("duration_ms must be non-negative")

    raw_fields: dict[str, Any] = {
        field_name: getattr(event, field_name)
        for field_name in ALLOWED_EVENT_FIELDS
        if field_name in allowed_fields
    }

    for field_name, value in list(raw_fields.items()):
        if isinstance(value, str) and contains_secret(value):
            if reject_secrets:
                raise SecretLeakError(
                    f"Potential secret detected in harness event field {field_name!r}"
                )
            raw_fields[field_name] = "[REDACTED]"

    return raw_fields


def resolve_artifact_dir(artifact_dir: Path | None = None) -> Path:
    if artifact_dir is not None:
        return artifact_dir
    env_dir = os.getenv("HARNESS_ARTIFACT_DIR")
    return Path(env_dir) if env_dir else DEFAULT_ARTIFACT_DIR


def write_harness_artifact(
    event: HarnessRunEvent,
    *,
    artifact_dir: Path | None = None,
    allowed_fields: frozenset[str] = LOCAL_ARTIFACT_FIELDS,
    reject_secrets: bool = True,
) -> Path:
    """Persist one immutable redacted JSON artifact per run_id."""
    payload = serialize_event(
        event,
        allowed_fields=allowed_fields,
        reject_secrets=reject_secrets,
    )
    target_dir = resolve_artifact_dir(artifact_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / f"{validate_run_id(event.run_id)}.json"
    target_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return target_path


def write_redacted_harness_artifact(
    event: HarnessRunEvent,
    *,
    artifact_dir: Path | None = None,
    allowed_fields: frozenset[str] = LOCAL_ARTIFACT_FIELDS,
) -> tuple[Path, bool]:
    """Persist an artifact, redacting secret-bearing fields instead of dropping the run.

    Returns the artifact path and whether any field had to be redacted, so redaction
    failures stay visible to historical metrics.
    """
    try:
        return write_harness_artifact(
            event, artifact_dir=artifact_dir, allowed_fields=allowed_fields
        ), False
    except SecretLeakError:
        path = write_harness_artifact(
            event,
            artifact_dir=artifact_dir,
            allowed_fields=allowed_fields,
            reject_secrets=False,
        )
        return path, True


def detect_environment() -> str:
    if os.getenv("GITHUB_ACTIONS", "").lower() == "true" or os.getenv("CI", "").lower() == "true":
        return "ci"
    return "local"


def _git_output(args: list[str], root: Path) -> str | None:
    """Return stripped stdout ("" for empty output), or None when git fails."""
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def collect_repo_metadata(root: Path | None = None) -> dict[str, str | None]:
    repo_root = root or Path(__file__).resolve().parent.parent
    branch = os.getenv("GITHUB_HEAD_REF") or os.getenv("GITHUB_REF_NAME")
    if not branch:
        branch = _git_output(["rev-parse", "--abbrev-ref", "HEAD"], repo_root) or None
    commit = os.getenv("GITHUB_SHA") or (
        _git_output(["rev-parse", "--short=12", "HEAD"], repo_root) or None
    )
    if commit and len(commit) > 12:
        commit = commit[:12]

    plan: str | None = None
    workboard_path = repo_root / ".harness" / "workboard.json"
    if workboard_path.is_file():
        with suppress(OSError, json.JSONDecodeError, TypeError):
            data = json.loads(workboard_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("active_plan"), str):
                plan = data["active_plan"]

    return {
        "environment": detect_environment(),
        "branch": branch,
        "commit": commit,
        "plan": plan,
    }


def parse_junit_xml(path: Path) -> tuple[int, int, int] | None:
    """Parse pytest JUnit XML into (tests_total, tests_passed, tests_failed)."""
    if not path.is_file():
        return None
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8"))
    except (OSError, ET.ParseError):
        return None

    suites = list(root.findall("testsuite")) if root.tag == "testsuites" else [root]
    total = 0
    failed = 0
    skipped = 0
    try:
        for suite in suites:
            total += int(suite.attrib.get("tests", "0"))
            failed += int(suite.attrib.get("failures", "0")) + int(suite.attrib.get("errors", "0"))
            skipped += int(suite.attrib.get("skipped", "0"))
    except ValueError:
        return None
    passed = max(0, total - failed - skipped)
    return total, passed, failed


def parse_evaluation_live_json(path: Path) -> tuple[int, int, int] | None:
    """Parse redacted evaluation-live.json into (tests_total, tests_passed, tests_failed)."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        summary = data["summary"]
        total = int(summary["total_turns"])
        passed = int(summary["passed_turns"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    failed = max(0, total - passed)
    return total, passed, failed


def parse_review_summary_json(path: Path) -> tuple[int, int] | None:
    """Parse review_diff --summary-json output into (review_errors, review_warnings)."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        errors = int(data["review_errors"])
        warnings = int(data["review_warnings"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    return errors, warnings


def collect_diff_stats(
    root: Path | None = None,
    *,
    base_ref: str | None = None,
    head_ref: str | None = None,
) -> tuple[int | None, int | None, int | None]:
    """Read git diff --numstat into (files_changed, diff_insertions, diff_deletions).

    Without explicit refs, ``HARNESS_DIFF_BASE``/``HARNESS_DIFF_HEAD`` describe the change
    under test (CI checkouts are clean, so ``git diff HEAD`` would always be empty).
    A clean diff yields zeros; ``None`` means the size could not be determined.
    """
    repo_root = root or Path(__file__).resolve().parent.parent
    base_ref = base_ref or os.getenv("HARNESS_DIFF_BASE") or None
    head_ref = head_ref or os.getenv("HARNESS_DIFF_HEAD") or None
    if base_ref and set(base_ref) == {"0"}:
        # A push that creates a branch reports an all-zero "before" commit.
        base_ref = None
    args = ["diff", "--numstat"]
    if base_ref and head_ref:
        args.append(f"{base_ref}...{head_ref}")
    else:
        args.append("HEAD")
    raw = _git_output(args, repo_root)
    if raw is None:
        return None, None, None

    files = 0
    insertions = 0
    deletions = 0
    for line in raw.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        files += 1
        ins_text, del_text = parts[0], parts[1]
        if ins_text.isdigit():
            insertions += int(ins_text)
        if del_text.isdigit():
            deletions += int(del_text)
    return files, insertions, deletions


@dataclass(frozen=True)
class HarnessTelemetryConfig:
    enabled: bool
    public_key: str | None = None
    secret_key: str | None = None
    base_url: str | None = None

    @classmethod
    def from_env(cls) -> HarnessTelemetryConfig:
        if os.getenv("HARNESS_TELEMETRY", "1").strip() == "0":
            return cls(enabled=False)
        public_key = os.getenv("HARNESS_LANGFUSE_PUBLIC_KEY")
        secret_key = os.getenv("HARNESS_LANGFUSE_SECRET_KEY")
        base_url = os.getenv("HARNESS_LANGFUSE_BASE_URL") or DEFAULT_LANGFUSE_BASE_URL
        return cls(
            enabled=bool(public_key and secret_key),
            public_key=public_key,
            secret_key=secret_key,
            base_url=base_url,
        )


class HarnessTelemetry:
    """Best-effort optional Langfuse reporter under the ``coding-harness-run`` namespace."""

    def __init__(
        self,
        config: HarnessTelemetryConfig | None = None,
        *,
        client: Any = None,
    ) -> None:
        self.config = config or HarnessTelemetryConfig.from_env()
        self._client: Any = client
        if self._client is None and self.config.enabled:
            try:
                from langfuse import Langfuse

                # Always pass the host explicitly so the SDK never falls back to the
                # runtime's LANGFUSE_BASE_URL/LANGFUSE_HOST and mixes the two projects.
                self._client = Langfuse(
                    public_key=self.config.public_key,
                    secret_key=self.config.secret_key,
                    base_url=self.config.base_url or DEFAULT_LANGFUSE_BASE_URL,
                )
            except Exception:
                self._client = None

    @property
    def available(self) -> bool:
        return self._client is not None

    def record_run(self, event: HarnessRunEvent) -> bool:
        """Emit one redacted coding-harness-run observation; never raises."""
        if not self.available:
            return False
        try:
            payload = serialize_event(
                event,
                allowed_fields=LANGFUSE_METADATA_FIELDS,
                reject_secrets=True,
            )
            pass_rate = calculate_pass_rate(event.tests_passed, event.tests_total)
            with self._client.start_as_current_observation(
                as_type="span",
                name=TRACE_NAMESPACE,
                input={
                    "run_id": payload["run_id"],
                    "stage": payload["stage"],
                    "command": payload["command"],
                    "environment": payload["environment"],
                },
                metadata=payload,
            ) as obs:
                obs.update(
                    output={
                        "status": payload["status"],
                        "exit_code": payload["exit_code"],
                        "duration_ms": payload["duration_ms"],
                        "pass_rate": pass_rate,
                        "review_errors": payload["review_errors"],
                        "review_warnings": payload["review_warnings"],
                    }
                )
                if pass_rate is not None:
                    self._client.score_current_trace(
                        name="harness_pass_rate",
                        value=pass_rate,
                        data_type="NUMERIC",
                    )
                self._client.score_current_trace(
                    name="harness_duration_ms",
                    value=float(event.duration_ms),
                    data_type="NUMERIC",
                )
                if event.review_errors is not None:
                    self._client.score_current_trace(
                        name="harness_review_errors",
                        value=float(event.review_errors),
                        data_type="NUMERIC",
                    )
            self.flush()
            return True
        except Exception:
            return False

    def flush(self) -> None:
        if self._client is not None:
            with suppress(Exception):
                self._client.flush()
