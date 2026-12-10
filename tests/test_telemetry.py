from sql_agent.telemetry import Telemetry, TelemetryConfig


def test_telemetry_is_safe_when_disabled() -> None:
    telemetry = Telemetry(TelemetryConfig(enabled=False))
    with telemetry.turn(session_id="test-session", question="hello") as observation:
        observation.update(output={"ok": True})
    with telemetry.observe(name="database-execution") as observation:
        observation.update(output={"rows": 0})
    telemetry.flush()
    assert telemetry.available is False


def test_missing_credentials_disable_langfuse(monkeypatch) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert TelemetryConfig.from_env().enabled is False
