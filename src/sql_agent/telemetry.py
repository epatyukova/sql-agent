"""Optional Langfuse instrumentation with a no-op fallback."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TelemetryConfig:
    enabled: bool
    public_key: str | None = None
    secret_key: str | None = None
    base_url: str | None = None

    @classmethod
    def from_env(cls) -> TelemetryConfig:
        import os

        public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
        secret_key = os.getenv("LANGFUSE_SECRET_KEY")
        return cls(
            enabled=bool(public_key and secret_key),
            public_key=public_key,
            secret_key=secret_key,
            base_url=os.getenv("LANGFUSE_BASE_URL"),
        )


class Telemetry:
    """Keep Langfuse calls out of application logic and never fail the app."""

    def __init__(self, config: TelemetryConfig | None = None) -> None:
        self.config = config or TelemetryConfig.from_env()
        self._client: Any = None
        if self.config.enabled:
            try:
                from langfuse import get_client

                self._client = get_client()
            except Exception:
                self._client = None

    @property
    def available(self) -> bool:
        return self._client is not None

    @contextmanager
    def turn(self, *, session_id: str, question: str) -> Iterator[Any]:
        if not self.available:
            yield _NoopObservation()
            return
        try:
            with self._client.start_as_current_observation(
                as_type="agent", name="sql-agent-turn", input={"question": question}
            ) as observation:
                try:
                    from langfuse import propagate_attributes

                    with propagate_attributes(session_id=session_id):
                        yield observation
                except Exception:
                    yield observation
        except Exception:
            yield _NoopObservation()

    @contextmanager
    def observe(self, *, name: str, kind: str = "span", input: Any = None) -> Iterator[Any]:
        if not self.available:
            yield _NoopObservation()
            return
        try:
            with self._client.start_as_current_observation(
                as_type=kind, name=name, input=input
            ) as observation:
                yield observation
        except Exception:
            yield _NoopObservation()

    def flush(self) -> None:
        if self._client is not None:
            try:
                self._client.flush()
            except Exception:
                pass


class _NoopObservation:
    def update(self, **_: Any) -> None:
        return


telemetry = Telemetry()
