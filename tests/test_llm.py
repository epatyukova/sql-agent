import json

import httpx

from sql_agent.llm import OllamaClient
from sql_agent.models import (
    ModelAction,
    QueryResult,
    SchemaSummary,
    SchemaTable,
    TurnOutcome,
    TurnResult,
)


def _sample_schema() -> SchemaSummary:
    return SchemaSummary(
        tables=(
            SchemaTable("category", (("category_id", "integer"), ("name", "text"))),
            SchemaTable("payment", (("payment_id", "integer"), ("amount", "numeric"))),
        )
    )


def test_ollama_client_parses_query_decision_and_usage() -> None:
    captured_payload: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        captured_payload.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "action": "query",
                            "sql": "SELECT name FROM category",
                            "question": None,
                            "explanation": "Lists all film categories.",
                        }
                    ),
                },
                "prompt_eval_count": 312,
                "eval_count": 48,
            },
        )

    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen2.5-coder:3b",
        transport=httpx.MockTransport(handler),
    )

    decision = client.generate_decision(
        question="List all categories",
        schema=_sample_schema(),
        history=[],
    )

    assert decision.action is ModelAction.QUERY
    assert decision.sql == "SELECT name FROM category"
    assert decision.explanation == "Lists all film categories."
    assert decision.usage is not None
    assert decision.usage.input_tokens == 312
    assert decision.usage.output_tokens == 48
    assert captured_payload["model"] == "qwen2.5-coder:3b"
    assert captured_payload["stream"] is False
    assert isinstance(captured_payload["format"], dict)


def test_ollama_client_includes_prior_sql_context_for_followups() -> None:
    captured_messages: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        captured_messages.extend(payload["messages"])
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "action": "query",
                            "sql": (
                                "SELECT c.name, SUM(p.amount) FROM category c WHERE i.store_id = 2"
                            ),
                            "question": None,
                            "explanation": "Filtered previous revenue query to store 2.",
                        }
                    ),
                }
            },
        )

    prior_turn = TurnResult(
        question="Which film categories earned the most rental revenue in 2025?",
        outcome=TurnOutcome.SUCCESS_WITH_ROWS,
        sql="SELECT c.name, SUM(p.amount) AS revenue FROM category c GROUP BY c.name",
        query_result=QueryResult(
            columns=("name", "revenue"),
            rows=(("Sports", 5000.0),),
            row_count=1,
        ),
    )

    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen2.5-coder:3b",
        transport=httpx.MockTransport(handler),
    )
    decision = client.generate_decision(
        question="What about store 2?",
        schema=_sample_schema(),
        history=[prior_turn],
    )

    assert decision.action is ModelAction.QUERY
    assert any("SUM(p.amount)" in msg["content"] for msg in captured_messages)
    assert captured_messages[-1]["content"] == "What about store 2?"


def test_ollama_client_parses_clarification_decision() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "action": "clarify",
                            "sql": None,
                            "question": "Do you mean highest rental revenue or most rentals?",
                            "explanation": "Best performing can be measured multiple ways.",
                        }
                    ),
                }
            },
        )

    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen2.5-coder:3b",
        transport=httpx.MockTransport(handler),
    )
    decision = client.generate_decision(
        question="Which films performed best?",
        schema=_sample_schema(),
        history=[],
    )

    assert decision.action is ModelAction.CLARIFY
    assert decision.sql is None
    assert decision.question is not None
    assert "revenue" in decision.question.lower()


def test_ollama_client_handles_malformed_json_gracefully() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": "not valid json"}},
        )

    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen2.5-coder:3b",
        transport=httpx.MockTransport(handler),
    )
    decision = client.generate_decision(
        question="Count films",
        schema=_sample_schema(),
        history=[],
    )

    assert decision.action is ModelAction.REFUSE
    assert "invalid structured response" in decision.explanation.lower()
