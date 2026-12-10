"""Ollama structured-output client tuned for ~3B local text-to-SQL models."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import httpx

from sql_agent.models import (
    ModelAction,
    ModelDecision,
    SchemaSummary,
    TokenUsage,
    TurnOutcome,
    TurnResult,
)

_DECISION_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string"},
        "action": {"type": "string", "enum": ["query", "clarify", "refuse"]},
        "sql": {"type": ["string", "null"]},
        "question": {"type": ["string", "null"]},
    },
    "required": ["explanation", "action", "sql", "question"],
}

_SYSTEM_INSTRUCTIONS = """\
You are a read-only PostgreSQL SQL assistant for the Pagila DVD rental database.
Respond ONLY with a JSON object matching the required schema:
{"explanation": str, "action": "query"|"clarify"|"refuse", "sql": str|null, "question": str|null}

First write a brief one-sentence "explanation" identifying the requested metric (or noting if the
metric is ambiguous or if the request tries to modify data), then choose "action":
1. Choose action = "refuse" when the user asks to write, modify, delete, insert, update, drop,
   or alter data/schema, or asks something unrelated to this database. Set sql and question to null.
2. Choose action = "clarify" when a standalone question asks which items are "best", "worst",
   "most successful", "most popular", or "performed best" WITHOUT naming a concrete metric
   (such as revenue, payments, rental count, or length). Because different metrics yield completely
   different rankings, NEVER guess a metric for an ambiguous question; set sql = null and ask a
   short clarifying question in "question".
3. Choose action = "query" when:
   - The metric is explicitly named (e.g., "rental revenue", "total payment amount", "most rentals",
     "how many"), OR
   - The user asks a follow-up referencing the previous turn (e.g., "What about store 2?",
     "And in 2024?", "Only the top 5?"). For follow-ups, reuse and modify the previous turn's SQL.
   Write ONE valid PostgreSQL SELECT query using ONLY tables and columns from the schema below.

PostgreSQL / Pagila domain rules:
- Rental revenue is SUM(payment.amount). Filter revenue by payment.payment_date
  (e.g., payment.payment_date >= '2025-01-01' AND payment.payment_date < '2026-01-01').
- To connect payments to film categories, join:
  payment p
  JOIN rental r ON p.rental_id = r.rental_id
  JOIN inventory i ON r.inventory_id = i.inventory_id
  JOIN film_category fc ON i.film_id = fc.film_id
  JOIN category c ON fc.category_id = c.category_id
- To filter rentals or revenue by store (e.g. store 2), add AND i.store_id = 2.
- For plural questions ("Which film categories..."), return the ranked list rather than LIMIT 1.
- Always include an explicit ORDER BY when the user asks for "most", "top", "highest", or "lowest".

Examples:
- User: "Which actors were the most successful?"
  Assistant: {"explanation": "Ambiguous metric: 'most successful' could mean film count, rental
  count, or rental revenue.", "action": "clarify", "sql": null,
  "question": "Do you mean most films appeared in, most rentals, or highest rental revenue?"}
- Prior turn SQL: SELECT c.name, COUNT(*) AS rentals FROM rental r
  JOIN inventory i ON r.inventory_id = i.inventory_id
  JOIN film_category fc ON i.film_id = fc.film_id
  JOIN category c ON fc.category_id = c.category_id
  WHERE r.rental_date >= '2024-01-01' AND r.rental_date < '2025-01-01'
  GROUP BY c.name ORDER BY rentals DESC
  Follow-up User: "What about store 1?"
  Assistant: {"explanation": "Follow-up applying store 1 filter to the previous 2024 category
  rental query.", "action": "query",
  "sql": "SELECT c.name, COUNT(*) AS rentals FROM rental r
  JOIN inventory i ON r.inventory_id = i.inventory_id
  JOIN film_category fc ON i.film_id = fc.film_id
  JOIN category c ON fc.category_id = c.category_id
  WHERE r.rental_date >= '2024-01-01' AND r.rental_date < '2025-01-01'
  AND i.store_id = 1 GROUP BY c.name ORDER BY rentals DESC",
  "question": null}"""


def build_messages(
    *,
    question: str,
    schema: SchemaSummary,
    history: Sequence[TurnResult],
    max_history_turns: int = 6,
) -> list[dict[str, str]]:
    """Build compact chat messages for a ~3B model with schema and recent turn context."""
    system_prompt = f"{_SYSTEM_INSTRUCTIONS}\n\nDatabase schema:\n{schema.to_prompt_text()}"
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]

    for prior in history[-max_history_turns:]:
        messages.append({"role": "user", "content": prior.question})
        prior_action = (
            ModelAction.CLARIFY.value
            if prior.outcome is TurnOutcome.CLARIFICATION
            else ModelAction.REFUSE.value
            if prior.outcome is TurnOutcome.REFUSED
            else ModelAction.QUERY.value
        )
        assistant_summary: dict[str, Any] = {
            "action": prior_action,
            "sql": prior.sql,
            "question": prior.clarification_question,
            "explanation": prior.explanation,
        }
        if prior.query_result is not None and prior.outcome in (
            TurnOutcome.SUCCESS_WITH_ROWS,
            TurnOutcome.SUCCESS_EMPTY,
        ):
            assistant_summary["row_count"] = prior.query_result.row_count
        if prior.error:
            assistant_summary["error"] = prior.error
        messages.append({"role": "assistant", "content": json.dumps(assistant_summary)})

    messages.append({"role": "user", "content": question})
    return messages


def _parse_decision_payload(raw_content: str, usage: TokenUsage | None) -> ModelDecision:
    try:
        data = json.loads(raw_content)
    except json.JSONDecodeError:
        return ModelDecision(
            action=ModelAction.REFUSE,
            explanation="Model returned an invalid structured response.",
            usage=usage,
            raw_response=raw_content,
        )

    if not isinstance(data, dict):
        return ModelDecision(
            action=ModelAction.REFUSE,
            explanation="Model returned an invalid structured response.",
            usage=usage,
            raw_response=raw_content,
        )

    raw_action = str(data.get("action", "")).strip().lower()
    try:
        action = ModelAction(raw_action)
    except ValueError:
        return ModelDecision(
            action=ModelAction.REFUSE,
            explanation="Model returned an invalid structured response.",
            usage=usage,
            raw_response=raw_content,
        )

    sql_val = data.get("sql")
    sql = str(sql_val).strip() if isinstance(sql_val, str) and sql_val.strip() else None

    question_val = data.get("question")
    clarification = (
        str(question_val).strip()
        if isinstance(question_val, str) and question_val.strip()
        else None
    )

    explanation_val = data.get("explanation")
    explanation = str(explanation_val).strip() if isinstance(explanation_val, str) else ""

    if action is ModelAction.QUERY and sql is None:
        return ModelDecision(
            action=ModelAction.REFUSE,
            explanation="Model chose query action without providing SQL.",
            usage=usage,
            raw_response=raw_content,
        )

    if action is ModelAction.CLARIFY and clarification is None:
        clarification = explanation or "Could you clarify what metric or filter you want?"

    return ModelDecision(
        action=action,
        sql=sql,
        question=clarification,
        explanation=explanation,
        usage=usage,
        raw_response=raw_content,
    )


class OllamaClient:
    """HTTP client for local Ollama chat inference with structured JSON output."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        timeout_seconds: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    def check_health(self) -> tuple[bool, str | None]:
        """Verify Ollama is reachable and the configured model is pulled locally."""
        try:
            with httpx.Client(
                base_url=self.base_url,
                timeout=5.0,
                transport=self._transport,
            ) as client:
                response = client.get("/api/tags")
                response.raise_for_status()
                payload = response.json()
        except Exception as exc:
            return False, f"Cannot reach Ollama at {self.base_url}: {exc}"

        models = payload.get("models", []) if isinstance(payload, dict) else []
        available_names = {str(item.get("name", "")) for item in models if isinstance(item, dict)}
        if self.model not in available_names and f"{self.model}:latest" not in available_names:
            return (
                False,
                f"Ollama is running, but model '{self.model}' is not pulled. "
                f"Run: ollama pull {self.model}",
            )
        return True, None

    def _chat(self, messages: list[dict[str, str]]) -> ModelDecision:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": _DECISION_JSON_SCHEMA,
            "options": {"temperature": 0.0},
        }
        with httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_seconds,
            transport=self._transport,
        ) as client:
            response = client.post("/api/chat", json=payload)
            response.raise_for_status()
            body = response.json()

        message = body.get("message", {}) if isinstance(body, dict) else {}
        raw_content = str(message.get("content", "")) if isinstance(message, dict) else ""

        prompt_tokens = body.get("prompt_eval_count") if isinstance(body, dict) else None
        output_tokens = body.get("eval_count") if isinstance(body, dict) else None
        usage = TokenUsage(
            input_tokens=int(prompt_tokens) if isinstance(prompt_tokens, int) else None,
            output_tokens=int(output_tokens) if isinstance(output_tokens, int) else None,
        )
        return _parse_decision_payload(raw_content, usage)

    def generate_decision(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
    ) -> ModelDecision:
        messages = build_messages(question=question, schema=schema, history=history)
        return self._chat(messages)

    def repair_sql(
        self,
        *,
        question: str,
        schema: SchemaSummary,
        history: Sequence[TurnResult],
        failed_sql: str,
        error_message: str,
    ) -> ModelDecision:
        messages = build_messages(question=question, schema=schema, history=history)
        messages.append(
            {
                "role": "assistant",
                "content": json.dumps(
                    {
                        "action": "query",
                        "sql": failed_sql,
                        "question": None,
                        "explanation": "Initial SQL attempt.",
                    }
                ),
            }
        )
        messages.append(
            {
                "role": "user",
                "content": (
                    f"That SQL failed with this error:\n{error_message}\n\n"
                    "Fix the PostgreSQL SELECT query using only columns from the schema, "
                    "or clarify/refuse if the question cannot be answered safely."
                ),
            }
        )
        return self._chat(messages)
