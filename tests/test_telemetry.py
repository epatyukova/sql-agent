from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from sql_agent.telemetry import Telemetry, TelemetryConfig


class _FakeObservation:
    def __init__(self, record: dict[str, Any]) -> None:
        self._record = record

    def update(self, **kwargs: Any) -> None:
        self._record.setdefault("updates", []).append(kwargs)


class _FakeLangfuseClient:
    def __init__(self, *, fail_on_call: bool = False) -> None:
        self.fail_on_call = fail_on_call
        self.observations: list[dict[str, Any]] = []
        self.scores: list[dict[str, Any]] = []
        self.datasets: list[str] = []
        self.dataset_items: list[dict[str, Any]] = []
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

    def create_dataset(self, *, name: str, **_: Any) -> None:
        self.datasets.append(name)

    def create_dataset_item(self, **kwargs: Any) -> None:
        self.dataset_items.append(kwargs)

    def flush(self) -> None:
        if self.fail_on_call:
            raise RuntimeError("langfuse outage")
        self.flushed = True


def test_telemetry_is_safe_when_disabled() -> None:
    telemetry = Telemetry(TelemetryConfig(enabled=False))
    with telemetry.turn(session_id="test-session", question="hello") as observation:
        observation.update(output={"ok": True})
    with telemetry.observe(name="database-execution", kind="tool") as observation:
        observation.update(output={"rows": 0})
    with telemetry.generation(name="sql-generation", model="qwen2.5-coder:3b") as gen:
        gen.update(output={"sql": "SELECT 1"}, usage_details={"input": 10, "output": 5})
    telemetry.score_current_trace(name="outcome_match", value=1.0)
    assert telemetry.sync_eval_dataset(dataset_name="ds", items=[]) is False
    telemetry.flush()
    assert telemetry.available is False


def test_missing_credentials_disable_langfuse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert TelemetryConfig.from_env(load_dotenv_file=False).enabled is False


def test_telemetry_records_nested_observations_scores_and_dataset() -> None:
    fake_client = _FakeLangfuseClient()
    telemetry = Telemetry(TelemetryConfig(enabled=True), client=fake_client)

    with telemetry.turn(session_id="s-1", question="Top categories?", tags=["model:qwen"]) as turn:
        with telemetry.generation(
            name="sql-generation",
            model="qwen2.5-coder:3b",
            input=[{"role": "user", "content": "Top categories?"}],
            model_parameters={"temperature": 0.0},
        ) as gen:
            gen.update(output={"action": "query"}, usage_details={"input": 100, "output": 30})
        with telemetry.observe(name="sql-validation", kind="guardrail", input={"sql": "SELECT 1"}):
            pass
        telemetry.score_current_trace(name="outcome_match", value=1.0, data_type="NUMERIC")
        turn.update(output={"outcome": "success_with_rows"})

    synced = telemetry.sync_eval_dataset(
        dataset_name="sql-agent-eval",
        items=[{"id": "case-1", "input": {"question": "Top categories?"}}],
    )
    telemetry.flush()

    assert telemetry.available is True
    assert [obs["as_type"] for obs in fake_client.observations] == [
        "agent",
        "generation",
        "guardrail",
    ]
    assert fake_client.observations[1]["model"] == "qwen2.5-coder:3b"
    assert fake_client.observations[1]["updates"][0]["usage_details"] == {
        "input": 100,
        "output": 30,
    }
    assert fake_client.scores[0]["name"] == "outcome_match"
    assert synced is True
    assert fake_client.datasets == ["sql-agent-eval"]
    assert fake_client.flushed is True


def test_telemetry_never_raises_on_langfuse_outage() -> None:
    broken = _FakeLangfuseClient(fail_on_call=True)
    telemetry = Telemetry(TelemetryConfig(enabled=True), client=broken)

    with telemetry.turn(session_id="s-2", question="hello") as turn:
        turn.update(output={"ok": True})
    with telemetry.generation(name="sql-generation", model="qwen2.5-coder:3b") as gen:
        gen.update(output={"ok": True})
    telemetry.score_current_trace(name="outcome_match", value=1.0)
    telemetry.flush()


class _BrokenUpdateClient:
    """Enters observations normally, but their updates and cleanup fail."""

    def __init__(self) -> None:
        self.exits: list[type[BaseException] | None] = []

    @contextmanager
    def start_as_current_observation(self, **_: Any) -> Iterator[Any]:
        class _Observation:
            def update(self, **__: Any) -> None:
                raise RuntimeError("langfuse update failed")

        try:
            yield _Observation()
        except BaseException as exc:
            self.exits.append(type(exc))
            raise
        else:
            self.exits.append(None)
        raise RuntimeError("langfuse exit failed")


def test_telemetry_sdk_failures_after_entering_never_abort_the_caller() -> None:
    client = _BrokenUpdateClient()
    telemetry = Telemetry(TelemetryConfig(enabled=True), client=client)

    with telemetry.turn(session_id="s-3", question="hello") as turn:
        with telemetry.observe(name="evaluation-turn", kind="evaluator") as eval_obs:
            eval_obs.update(output={"passed": True})
        turn.update(output={"ok": True})

    assert client.exits == [None, None]


def test_telemetry_propagates_application_errors_unchanged() -> None:
    client = _BrokenUpdateClient()
    telemetry = Telemetry(TelemetryConfig(enabled=True), client=client)

    with (
        pytest.raises(ValueError, match="application failure"),
        telemetry.observe(name="database-execution", kind="tool"),
    ):
        raise ValueError("application failure")

    assert client.exits == [ValueError]
