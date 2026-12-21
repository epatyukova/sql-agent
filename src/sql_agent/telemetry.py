"""Optional Langfuse instrumentation with a no-op fallback."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from typing import Any

from dotenv import load_dotenv


@dataclass(frozen=True)
class TelemetryConfig:
    enabled: bool
    public_key: str | None = None
    secret_key: str | None = None
    base_url: str | None = None

    @classmethod
    def from_env(cls, *, load_dotenv_file: bool = False) -> TelemetryConfig:
        if load_dotenv_file:
            load_dotenv()

        public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
        secret_key = os.getenv("LANGFUSE_SECRET_KEY")
        return cls(
            enabled=bool(public_key and secret_key),
            public_key=public_key,
            secret_key=secret_key,
            base_url=os.getenv("LANGFUSE_BASE_URL"),
        )


class _NoopObservation:
    def update(self, **_: Any) -> None:
        return


class _SafeObservation:
    """Forward updates to the SDK observation without letting SDK errors escape."""

    def __init__(self, observation: Any) -> None:
        self._observation = observation

    def update(self, **kwargs: Any) -> None:
        with suppress(Exception):
            self._observation.update(**kwargs)


@contextmanager
def _best_effort(enter: Callable[[ExitStack], Any]) -> Iterator[Any]:
    """Yield exactly once; SDK failures degrade to a no-op, application errors propagate."""
    stack = ExitStack()
    try:
        observation = enter(stack)
    except Exception:
        with suppress(Exception):
            stack.close()
        yield _NoopObservation()
        return
    try:
        yield _SafeObservation(observation)
    except BaseException:
        exc_type, exc_value, exc_tb = sys.exc_info()
        with suppress(Exception):
            stack.__exit__(exc_type, exc_value, exc_tb)
        raise
    with suppress(Exception):
        stack.close()


class Telemetry:
    """Keep Langfuse calls out of application logic and never fail the app."""

    def __init__(
        self,
        config: TelemetryConfig | None = None,
        *,
        client: Any = None,
    ) -> None:
        self.config = config or TelemetryConfig.from_env()
        self._client: Any = client
        if self._client is None and self.config.enabled:
            try:
                from langfuse import get_client

                self._client = get_client()
            except Exception:
                self._client = None

    @property
    def available(self) -> bool:
        return self._client is not None

    @contextmanager
    def turn(
        self,
        *,
        session_id: str,
        question: str,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        if not self.available:
            yield _NoopObservation()
            return

        def enter(stack: ExitStack) -> Any:
            observation = stack.enter_context(
                self._client.start_as_current_observation(
                    as_type="agent",
                    name="sql-agent-turn",
                    input={"question": question},
                    metadata=metadata,
                )
            )
            with suppress(Exception):
                from langfuse import propagate_attributes

                stack.enter_context(
                    propagate_attributes(
                        session_id=session_id,
                        tags=tags,
                        trace_name="sql-agent-turn",
                    )
                )
            return observation

        with _best_effort(enter) as observation:
            yield observation

    @contextmanager
    def observe(
        self,
        *,
        name: str,
        kind: str = "span",
        input: Any = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        if not self.available:
            yield _NoopObservation()
            return
        with _best_effort(
            lambda stack: stack.enter_context(
                self._client.start_as_current_observation(
                    as_type=kind,
                    name=name,
                    input=input,
                    metadata=metadata,
                )
            )
        ) as observation:
            yield observation

    @contextmanager
    def generation(
        self,
        *,
        name: str,
        model: str,
        input: Any = None,
        model_parameters: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        if not self.available:
            yield _NoopObservation()
            return
        with _best_effort(
            lambda stack: stack.enter_context(
                self._client.start_as_current_observation(
                    as_type="generation",
                    name=name,
                    model=model,
                    input=input,
                    model_parameters=model_parameters,
                    metadata=metadata,
                )
            )
        ) as observation:
            yield observation

    def score_current_trace(
        self,
        *,
        name: str,
        value: float | str,
        data_type: str = "NUMERIC",
        comment: str | None = None,
    ) -> bool:
        if not self.available:
            return False
        try:
            self._client.score_current_trace(
                name=name,
                value=value,
                data_type=data_type,
                comment=comment,
            )
        except Exception:
            return False
        return True

    def sync_eval_dataset(
        self,
        *,
        dataset_name: str,
        items: list[dict[str, Any]],
        description: str = "Pagila terminal SQL agent behavioral evaluation cases",
    ) -> bool:
        """Best-effort idempotent dataset creation and item sync in Langfuse."""
        if not self.available:
            return False
        with suppress(Exception):
            # Dataset may already exist; continue attempting item sync.
            self._client.create_dataset(name=dataset_name, description=description)
        try:
            for item in items:
                self._client.create_dataset_item(
                    dataset_name=dataset_name,
                    id=str(item["id"]),
                    input=item.get("input"),
                    expected_output=item.get("expected_output"),
                    metadata=item.get("metadata"),
                )
            return True
        except Exception:
            return False

    def flush(self) -> bool:
        if self._client is None:
            return False
        try:
            self._client.flush()
        except Exception:
            return False
        return True


def create_telemetry(*, load_dotenv_file: bool = True) -> Telemetry:
    return Telemetry(TelemetryConfig.from_env(load_dotenv_file=load_dotenv_file))
