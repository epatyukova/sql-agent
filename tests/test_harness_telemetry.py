from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
HARNESS_CASES_PATH = REPO_ROOT / "evals" / "harness_cases.json"


def _load_script(name: str) -> Any:
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_harness_script_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    added_path = False
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
        added_path = True
    try:
        spec.loader.exec_module(module)
    finally:
        if added_path:
            sys.path.remove(str(SCRIPTS_DIR))
    return module


def _load_cases() -> dict[str, dict[str, Any]]:
    raw = json.loads(HARNESS_CASES_PATH.read_text(encoding="utf-8"))
    return {entry["id"]: entry for entry in raw}


def _sample_event(ht: Any, **overrides: Any) -> Any:
    defaults: dict[str, Any] = {
        "run_id": "harness-20261211T160000Z-abcd1234",
        "session_id": "session-1",
        "environment": "local",
        "stage": "ci",
        "command": "make ci",
        "provider": "cursor",
        "branch": "feat/harness-observability",
        "commit": "fe4bd7100854",
        "plan": ".cursor/plans/harness_observability_plan_20261211.plan.md",
        "started_at": "2026-12-11T16:00:00Z",
        "duration_ms": 1234,
        "status": "passed",
        "exit_code": 0,
        "tests_total": 66,
        "tests_passed": 66,
        "tests_failed": 0,
        "review_errors": 0,
        "review_warnings": 0,
    }
    defaults.update(overrides)
    return ht.HarnessRunEvent(**defaults)


class _FakeObservation:
    def __init__(self, record: dict[str, Any]) -> None:
        self._record = record

    def update(self, **kwargs: Any) -> None:
        self._record.setdefault("updates", []).append(kwargs)


class _FakeHarnessLangfuseClient:
    def __init__(self, *, fail_on_call: bool = False) -> None:
        self.fail_on_call = fail_on_call
        self.observations: list[dict[str, Any]] = []
        self.scores: list[dict[str, Any]] = []
        self.flushed = False

    @contextmanager
    def start_as_current_observation(self, **kwargs: Any) -> Iterator[_FakeObservation]:
        if self.fail_on_call:
            raise RuntimeError("langfuse outage")
        record = dict(kwargs)
        self.observations.append(record)
        yield _FakeObservation(record)

    def score_current_trace(self, **kwargs: Any) -> None:
        if self.fail_on_call:
            raise RuntimeError("langfuse outage")
        self.scores.append(kwargs)

    def flush(self) -> None:
        if self.fail_on_call:
            raise RuntimeError("langfuse outage")
        self.flushed = True


def test_checked_in_harness_cases_cover_core_categories() -> None:
    cases = _load_cases()
    expected_ids = {
        "allowlist-redaction",
        "secret-rejection",
        "disallowed-command-rejection",
        "missing-token-and-cost-null",
        "pass-rate-calculation",
        "langfuse-disabled-noop",
        "langfuse-outage-exit-code-preserved",
        "artifact-isolation-per-run-id",
        "repo-metadata-and-environment",
    }
    assert expected_ids.issubset(cases.keys())


def test_allowlist_redaction_strips_prompts_sql_rows_and_stdout() -> None:
    ht = _load_script("harness_telemetry")
    case = _load_cases()["allowlist-redaction"]

    redacted = ht.redact_payload(case["input"])
    for key in case["expected"]["forbidden_keys"]:
        assert key not in redacted
    for key in case["expected"]["required_keys"]:
        assert key in redacted


def test_secret_rejection_and_redaction_blocks_credentials(tmp_path: Path) -> None:
    ht = _load_script("harness_telemetry")
    case = _load_cases()["secret-rejection"]
    fake_secret = "sk-lf-" + "a1b2c3d4" * 2

    event = _sample_event(ht, branch=f"feat/{fake_secret}")
    with pytest.raises(ht.SecretLeakError) as exc_info:
        ht.write_harness_artifact(event, artifact_dir=tmp_path)
    assert fake_secret not in str(exc_info.value)
    assert list(tmp_path.glob("*.json")) == []

    # Inline DB credentials in a string field are also caught.
    dsn_event = _sample_event(ht, plan="postgresql://admin:supersecret@localhost:5432/pagila")
    with pytest.raises(ht.SecretLeakError):
        ht.serialize_event(dsn_event)

    # Redaction mode replaces secrets with [REDACTED].
    redacted = ht.redact_payload({"branch": f"feat/{fake_secret}"})
    assert redacted["branch"] == case["expected"]["redacted_value"]


def test_disallowed_command_and_environment_are_rejected() -> None:
    ht = _load_script("harness_telemetry")
    case = _load_cases()["disallowed-command-rejection"]

    bad_cmd_event = _sample_event(ht, command=case["input"]["command"])
    with pytest.raises(ValueError, match="Disallowed command"):
        ht.serialize_event(bad_cmd_event)

    bad_env_event = _sample_event(ht, environment="production")
    with pytest.raises(ValueError, match="Disallowed environment"):
        ht.serialize_event(bad_env_event)

    bad_run_id_event = _sample_event(ht, run_id="../escape")
    with pytest.raises(ValueError, match="Unsafe run_id"):
        ht.serialize_event(bad_run_id_event)


def test_missing_token_and_cost_fields_serialize_as_null() -> None:
    ht = _load_script("harness_telemetry")
    event = _sample_event(ht)
    payload = ht.serialize_event(event)

    assert payload["schema_version"] == 1
    assert payload["input_tokens"] is None
    assert payload["output_tokens"] is None
    assert payload["estimated_cost_usd"] is None
    assert payload["attempt"] is None


def test_pass_rate_calculation_cases() -> None:
    ht = _load_script("harness_telemetry")
    case = _load_cases()["pass-rate-calculation"]

    for sample in case["input"]["samples"]:
        assert ht.calculate_pass_rate(sample["passed"], sample["total"]) == sample["expected"]


def test_artifact_isolation_writes_one_file_per_run_id(tmp_path: Path) -> None:
    ht = _load_script("harness_telemetry")
    case = _load_cases()["artifact-isolation-per-run-id"]

    paths = [
        ht.write_harness_artifact(_sample_event(ht, run_id=run_id), artifact_dir=tmp_path)
        for run_id in case["input"]["run_ids"]
    ]

    assert len(set(paths)) == case["expected"]["distinct_files"]
    for path, run_id in zip(paths, case["input"]["run_ids"], strict=True):
        assert path.name == f"{run_id}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["run_id"] == run_id
        assert data["schema_version"] == 1


def test_repo_metadata_and_environment_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ht = _load_script("harness_telemetry")
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness" / "workboard.json").write_text(
        json.dumps({"active_plan": ".cursor/plans/harness_observability_plan_20261211.plan.md"}),
        encoding="utf-8",
    )

    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("GITHUB_HEAD_REF", "feat/harness-observability")
    monkeypatch.setenv("GITHUB_SHA", "abcdef1234567890")
    local_meta = ht.collect_repo_metadata(tmp_path)
    assert local_meta["environment"] == "local"
    assert local_meta["branch"] == "feat/harness-observability"
    assert local_meta["commit"] == "abcdef123456"
    assert local_meta["plan"] == ".cursor/plans/harness_observability_plan_20261211.plan.md"

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    ci_meta = ht.collect_repo_metadata(tmp_path)
    assert ci_meta["environment"] == "ci"


def test_harness_telemetry_ignores_runtime_langfuse_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    ht = _load_script("harness_telemetry")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-runtime-only")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-runtime-only")
    monkeypatch.delenv("HARNESS_LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("HARNESS_LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)

    cfg = ht.HarnessTelemetryConfig.from_env()
    assert cfg.enabled is False
    telemetry = ht.HarnessTelemetry(cfg)
    assert telemetry.available is False
    assert telemetry.record_run(_sample_event(ht)) is False


def test_harness_telemetry_records_coding_harness_run_and_isolates_outages() -> None:
    ht = _load_script("harness_telemetry")
    fake_client = _FakeHarnessLangfuseClient()
    telemetry = ht.HarnessTelemetry(
        ht.HarnessTelemetryConfig(enabled=True, public_key="pk", secret_key="sk"),
        client=fake_client,
    )

    event = _sample_event(ht, tests_total=10, tests_passed=9, tests_failed=1, review_errors=0)
    assert telemetry.record_run(event) is True
    assert fake_client.flushed is True
    assert fake_client.observations[0]["name"] == "coding-harness-run"
    assert fake_client.observations[0]["metadata"]["schema_version"] == 1
    assert fake_client.observations[0]["updates"][0]["output"]["pass_rate"] == 0.9
    score_names = {s["name"] for s in fake_client.scores}
    assert score_names == {"harness_pass_rate", "harness_duration_ms", "harness_review_errors"}

    broken_client = _FakeHarnessLangfuseClient(fail_on_call=True)
    broken_telemetry = ht.HarnessTelemetry(
        ht.HarnessTelemetryConfig(enabled=True, public_key="pk", secret_key="sk"),
        client=broken_client,
    )
    assert broken_telemetry.record_run(event) is False


def test_structured_summary_parsers_junit_eval_and_review(tmp_path: Path) -> None:
    ht = _load_script("harness_telemetry")
    review_diff = _load_script("review_diff")

    junit_path = tmp_path / "junit.xml"
    junit_path.write_text(
        '<testsuites><testsuite tests="10" failures="1" errors="1" skipped="1"/></testsuites>\n',
        encoding="utf-8",
    )
    assert ht.parse_junit_xml(junit_path) == (10, 7, 2)

    eval_path = tmp_path / "evaluation-live.json"
    eval_path.write_text(
        json.dumps({"summary": {"total_turns": 6, "passed_turns": 5}}),
        encoding="utf-8",
    )
    assert ht.parse_evaluation_live_json(eval_path) == (6, 5, 1)

    review_summary_path = tmp_path / "review-summary.json"
    review_diff.write_summary_json(
        review_summary_path,
        [
            review_diff.Finding("error", "src/a.py", "", "err"),
            review_diff.Finding("warning", "(diff)", "", "warn"),
        ],
    )
    assert ht.parse_review_summary_json(review_summary_path) == (1, 1)


def test_harness_run_preserves_exit_codes_and_respects_opt_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ht = _load_script("harness_telemetry")
    hr = _load_script("harness_run")

    # Passing command (exit 0) and failing command (exit 2) preserve exact exit codes
    # even when Langfuse throws an outage exception.
    broken_client = _FakeHarnessLangfuseClient(fail_on_call=True)
    broken_telemetry = ht.HarnessTelemetry(
        ht.HarnessTelemetryConfig(enabled=True, public_key="pk", secret_key="sk"),
        client=broken_client,
    )
    junit_path = tmp_path / "ci-junit.xml"
    junit_path.write_text(
        '<testsuite tests="5" failures="0" errors="0" skipped="0"/>\n',
        encoding="utf-8",
    )

    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)
    rc_ok = hr.run_instrumented(
        stage="ci",
        command_name="make ci",
        cmd=[sys.executable, "-c", "import sys; sys.exit(0)"],
        junit_xml=junit_path,
        artifact_dir=tmp_path,
        telemetry=broken_telemetry,
    )
    assert rc_ok == 0

    rc_fail = hr.run_instrumented(
        stage="ci",
        command_name="make ci",
        cmd=[sys.executable, "-c", "import sys; sys.exit(2)"],
        artifact_dir=tmp_path,
        telemetry=broken_telemetry,
    )
    assert rc_fail == 2

    artifacts = sorted(tmp_path.glob("harness-*.json"))
    assert len(artifacts) == 2
    payloads = [json.loads(p.read_text(encoding="utf-8")) for p in artifacts]
    by_code = {p["exit_code"]: p for p in payloads}
    assert by_code[0]["status"] == "passed"
    assert by_code[0]["tests_total"] == 5
    assert by_code[0]["tests_passed"] == 5
    assert by_code[0]["tests_failed"] == 0
    assert by_code[2]["status"] == "failed"

    # HARNESS_TELEMETRY=0 skips artifact emission and still returns exact exit code.
    opt_out_dir = tmp_path / "opt-out"
    monkeypatch.setenv("HARNESS_TELEMETRY", "0")
    assert (
        hr.run_instrumented(
            stage="ci",
            command_name="make ci",
            cmd=[sys.executable, "-c", "import sys; sys.exit(3)"],
            artifact_dir=opt_out_dir,
        )
        == 3
    )
    assert not opt_out_dir.exists()


def test_harness_run_never_fails_command_when_artifact_write_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hr = _load_script("harness_run")
    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)

    def _boom(*_: Any, **__: Any) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(hr, "write_redacted_harness_artifact", _boom)
    assert (
        hr.run_instrumented(
            stage="review",
            command_name="make review-diff",
            cmd=[sys.executable, "-c", "import sys; sys.exit(0)"],
        )
        == 0
    )


def test_harness_run_redacts_secret_metadata_and_skips_langfuse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ht = _load_script("harness_telemetry")
    hr = _load_script("harness_run")
    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)
    fake_secret = "sk-lf-" + "cafebabe" * 2
    monkeypatch.setattr(
        hr,
        "collect_repo_metadata",
        lambda _root=None: {
            "environment": "local",
            "branch": f"feat/{fake_secret}",
            "commit": "abc123",
            "plan": None,
        },
    )
    fake_client = _FakeHarnessLangfuseClient()
    telemetry = ht.HarnessTelemetry(
        ht.HarnessTelemetryConfig(enabled=True, public_key="pk", secret_key="sk"),
        client=fake_client,
    )

    rc = hr.run_instrumented(
        stage="ci",
        command_name="make ci",
        cmd=[sys.executable, "-c", "import sys; sys.exit(0)"],
        artifact_dir=tmp_path,
        telemetry=telemetry,
    )

    assert rc == 0
    [artifact] = list(tmp_path.glob("harness-*.json"))
    text = artifact.read_text(encoding="utf-8")
    assert fake_secret not in text
    assert json.loads(text)["branch"] == "[REDACTED]"
    assert fake_client.observations == []


def test_parse_junit_xml_returns_none_for_malformed_counts(tmp_path: Path) -> None:
    ht = _load_script("harness_telemetry")
    junit_path = tmp_path / "junit.xml"
    junit_path.write_text('<testsuite tests="many" failures="0"/>\n', encoding="utf-8")
    assert ht.parse_junit_xml(junit_path) is None


def test_harness_telemetry_config_reads_dedicated_env_vars_and_respects_opt_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ht = _load_script("harness_telemetry")
    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)
    monkeypatch.setenv("HARNESS_LANGFUSE_PUBLIC_KEY", "pk-harness-test")
    monkeypatch.setenv("HARNESS_LANGFUSE_SECRET_KEY", "sk-harness-test")
    monkeypatch.setenv("HARNESS_LANGFUSE_BASE_URL", "https://langfuse.example.test")

    cfg = ht.HarnessTelemetryConfig.from_env()
    assert cfg.enabled is True
    assert cfg.public_key == "pk-harness-test"
    assert cfg.secret_key == "sk-harness-test"
    assert cfg.base_url == "https://langfuse.example.test"

    monkeypatch.setenv("HARNESS_TELEMETRY", "0")
    disabled_cfg = ht.HarnessTelemetryConfig.from_env()
    assert disabled_cfg.enabled is False


def test_harness_telemetry_records_optional_tokens_and_rejects_secrets() -> None:
    ht = _load_script("harness_telemetry")
    fake_client = _FakeHarnessLangfuseClient()
    telemetry = ht.HarnessTelemetry(
        ht.HarnessTelemetryConfig(enabled=True, public_key="pk", secret_key="sk"),
        client=fake_client,
    )

    event = _sample_event(
        ht,
        provider="ollama",
        model="qwen2.5-coder:3b",
        input_tokens=320,
        output_tokens=85,
        estimated_cost_usd=None,
    )
    assert telemetry.record_run(event) is True
    metadata = fake_client.observations[0]["metadata"]
    assert metadata["provider"] == "ollama"
    assert metadata["model"] == "qwen2.5-coder:3b"
    assert metadata["input_tokens"] == 320
    assert metadata["output_tokens"] == 85
    assert metadata["estimated_cost_usd"] is None

    # A payload containing a secret is blocked before reaching the Langfuse client.
    fake_secret = "sk-lf-" + "cafebabe" * 2
    bad_event = _sample_event(ht, branch=f"feat/{fake_secret}")
    assert telemetry.record_run(bad_event) is False
    assert len(fake_client.observations) == 1


def test_harness_metrics_summarizes_events_github_timings_and_thresholds(tmp_path: Path) -> None:
    ht = _load_script("harness_telemetry")
    hm = _load_script("harness_metrics")

    events = [
        _sample_event(
            ht,
            run_id="harness-1",
            commit="aaa111",
            started_at="2026-12-11T10:00:00Z",
            duration_ms=1000,
            status="failed",
            exit_code=1,
            tests_total=10,
            tests_passed=8,
            tests_failed=2,
            review_errors=None,
        ),
        _sample_event(
            ht,
            run_id="harness-2",
            commit="aaa111",
            started_at="2026-12-11T10:05:00Z",
            duration_ms=1200,
            status="passed",
            exit_code=0,
            tests_total=10,
            tests_passed=10,
            tests_failed=0,
            review_errors=None,
        ),
        _sample_event(
            ht,
            run_id="harness-3",
            commit="bbb222",
            started_at="2026-12-11T11:00:00Z",
            duration_ms=800,
            status="passed",
            exit_code=0,
            tests_total=10,
            tests_passed=10,
            tests_failed=0,
            review_errors=1,
        ),
    ]
    for ev in events:
        ht.write_harness_artifact(ev, artifact_dir=tmp_path)

    loaded = hm.load_harness_events(tmp_path)
    summary = hm.summarize_harness_events(loaded)
    assert summary["total_runs"] == 3
    assert summary["passed_runs"] == 2
    assert summary["failed_runs"] == 1
    assert summary["first_pass_ci_success_rate"] == 0.5
    assert summary["evaluation_pass_rate"] == round(28 / 30, 4)
    assert summary["review_errors_total"] == 1
    assert summary["duration_ms_by_stage"]["ci"]["count"] == 3

    # Thresholds are NOT enforced when total_runs < min_runs (baseline-first policy).
    strict_policy = hm.ThresholdPolicy(
        min_runs=10,
        min_evaluation_pass_rate=0.99,
        max_review_errors=0,
    )
    not_ready = hm.evaluate_thresholds(summary, strict_policy)
    assert not_ready["enforced"] is False
    assert not_ready["violations"] == []

    # Once sufficient history exists, violations are surfaced.
    ready_policy = hm.ThresholdPolicy(
        min_runs=3,
        min_evaluation_pass_rate=0.99,
        min_first_pass_ci_success_rate=0.8,
        max_p95_duration_ms={"ci": 1000},
        max_review_errors=0,
    )
    enforced = hm.evaluate_thresholds(summary, ready_policy)
    assert enforced["enforced"] is True
    assert len(enforced["violations"]) == 4

    # Default CLI mode is reporting-only and always returns 0.
    report_path = tmp_path / "metrics.json"
    thresholds_path = tmp_path / "thresholds.json"
    thresholds_path.write_text(
        json.dumps({"min_runs": 3, "max_review_errors": 0}),
        encoding="utf-8",
    )
    assert (
        hm.main(
            [
                "--artifacts-dir",
                str(tmp_path),
                "--output",
                str(report_path),
                "--thresholds",
                str(thresholds_path),
            ]
        )
        == 0
    )
    assert (
        hm.main(
            [
                "--artifacts-dir",
                str(tmp_path),
                "--output",
                str(report_path),
                "--thresholds",
                str(thresholds_path),
                "--check-thresholds",
            ]
        )
        == 1
    )

    # GitHub workflow & PR latency metrics.
    gh_summary = hm.summarize_github_workflow_metrics(
        pull_requests=[
            {
                "created_at": "2026-12-11T10:00:00Z",
                "first_review_at": "2026-12-11T10:30:00Z",
                "merged_at": "2026-12-11T11:00:00Z",
                "head_sha": "sha1",
            }
        ],
        workflow_runs=[
            {
                "head_sha": "sha1",
                "status": "completed",
                "conclusion": "success",
                "created_at": "2026-12-11T10:01:00Z",
                "updated_at": "2026-12-11T10:10:00Z",
            }
        ],
    )
    assert gh_summary["first_pass_ci_success_rate"] == 1.0
    assert gh_summary["median_time_to_first_green_ci_minutes"] == 10.0
    assert gh_summary["median_time_to_first_review_minutes"] == 30.0
    assert gh_summary["median_time_to_merge_minutes"] == 60.0

    # Only the CI workflow decides first-pass success when a workflow path is given.
    mixed_runs = [
        {
            "head_sha": "sha2",
            "path": ".github/workflows/codeql.yml",
            "status": "completed",
            "conclusion": "failure",
            "created_at": "2026-12-11T12:00:00Z",
        },
        {
            "head_sha": "sha2",
            "path": hm.CI_WORKFLOW_PATH,
            "status": "completed",
            "conclusion": "success",
            "created_at": "2026-12-11T12:01:00Z",
        },
    ]
    assert hm.summarize_github_workflow_metrics([], mixed_runs)["first_pass_ci_success_rate"] == 0.0
    assert (
        hm.summarize_github_workflow_metrics([], mixed_runs, workflow_path=hm.CI_WORKFLOW_PATH)[
            "first_pass_ci_success_rate"
        ]
        == 1.0
    )


def test_harness_metrics_counts_redacted_artifacts_as_secret_redaction_failures(
    tmp_path: Path,
) -> None:
    ht = _load_script("harness_telemetry")
    hm = _load_script("harness_metrics")
    fake_secret = "sk-lf-" + "cafebabe" * 2

    _, clean_redacted = ht.write_redacted_harness_artifact(
        _sample_event(ht, run_id="harness-clean"), artifact_dir=tmp_path
    )
    _, leaky_redacted = ht.write_redacted_harness_artifact(
        _sample_event(ht, run_id="harness-leaky", branch=f"feat/{fake_secret}"),
        artifact_dir=tmp_path,
    )

    assert (clean_redacted, leaky_redacted) == (False, True)
    summary = hm.summarize_harness_events(hm.load_harness_events(tmp_path))
    assert summary["total_runs"] == 2
    assert summary["secret_redaction_failures"] == 1
    enforced = hm.evaluate_thresholds(
        summary, hm.ThresholdPolicy(min_runs=1, max_secret_redaction_failures=0)
    )
    assert enforced["violations"] == ["secret_redaction_failures 1 > 0"]


def test_incident_feedback_tracks_time_to_regression() -> None:
    hm = _load_script("harness_metrics")
    feedback = hm.summarize_incident_feedback(HARNESS_CASES_PATH)
    assert feedback["total_cases"] >= 10
    assert feedback["incident_regression_count"] >= 3
    assert feedback["median_time_to_regression_hours"] is not None
    assert feedback["median_time_to_regression_hours"] > 0.0
