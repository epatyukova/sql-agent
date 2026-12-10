"""Interactive terminal REPL entrypoint for the read-only Pagila SQL agent."""

from __future__ import annotations

from dataclasses import dataclass

from rich.console import Console
from rich.panel import Panel

from sql_agent.agent import SqlAgent
from sql_agent.config import AppConfig
from sql_agent.database import ReadOnlyDatabase
from sql_agent.formatting import render_turn_result
from sql_agent.llm import OllamaClient
from sql_agent.models import SessionState
from sql_agent.schema import SchemaInspector
from sql_agent.telemetry import Telemetry, create_telemetry


@dataclass(frozen=True)
class AgentRuntime:
    agent: SqlAgent
    config: AppConfig
    telemetry: Telemetry
    database: ReadOnlyDatabase
    model_client: OllamaClient
    schema_inspector: SchemaInspector


def build_runtime(
    config: AppConfig | None = None,
    telemetry: Telemetry | None = None,
) -> AgentRuntime:
    """Wire together application components with explicit dependency boundaries."""
    resolved_config = config or AppConfig.from_env(load_dotenv_file=True)
    resolved_telemetry = telemetry or create_telemetry(load_dotenv_file=False)
    database = ReadOnlyDatabase(
        resolved_config.database_url,
        timeout_ms=resolved_config.sql_timeout_ms,
        max_rows=resolved_config.sql_max_rows,
    )
    schema_inspector = SchemaInspector(database)
    model_client = OllamaClient(
        base_url=resolved_config.ollama_base_url,
        model=resolved_config.ollama_model,
        timeout_seconds=resolved_config.ollama_timeout_seconds,
    )
    agent = SqlAgent(
        model_client=model_client,
        database=database,
        schema_inspector=schema_inspector,
        telemetry=resolved_telemetry,
        max_rows=resolved_config.sql_max_rows,
        max_repair_attempts=resolved_config.max_repair_attempts,
    )
    return AgentRuntime(
        agent=agent,
        config=resolved_config,
        telemetry=resolved_telemetry,
        database=database,
        model_client=model_client,
        schema_inspector=schema_inspector,
    )


def _print_help(console: Console) -> None:
    console.print(
        Panel(
            "Ask natural-language questions about the Pagila DVD rental database.\n"
            "Follow-up questions reuse the current session context.\n\n"
            "Commands:\n"
            "  /help    Show this help message\n"
            "  /schema  Show the introspected PostgreSQL schema summary\n"
            "  /reset   Clear conversation history and start a new session\n"
            "  /exit    Quit the terminal session",
            title="sql-agent help",
            border_style="blue",
        )
    )


def run_repl() -> int:
    console = Console()
    runtime = build_runtime()
    session = SessionState()

    langfuse_status = "enabled" if runtime.telemetry.available else "disabled (no-op)"
    console.print(
        Panel(
            f"Model:    {runtime.config.ollama_model} ({runtime.config.ollama_base_url})\n"
            f"Database: {runtime.database.redacted_dsn}\n"
            f"Langfuse: {langfuse_status}\n"
            f"Session:  {session.session_id}\n\n"
            "Type a question, or /help for commands.",
            title="Pagila Read-Only SQL Agent",
            border_style="green",
        )
    )

    db_ok, db_error = runtime.database.ping()
    if not db_ok:
        console.print(f"[red]Database check failed:[/red] {db_error}")
        console.print("Start the local Pagila database with: make db-up")

    ollama_ok, ollama_error = runtime.model_client.check_health()
    if not ollama_ok:
        console.print(f"[red]Ollama check failed:[/red] {ollama_error}")

    try:
        while True:
            try:
                raw_input = console.input("\n[bold green]sql-agent>[/bold green] ")
            except EOFError:
                console.print("\nGoodbye.")
                break
            except KeyboardInterrupt:
                console.print("\nInterrupted. Type /exit to quit.")
                continue

            text = raw_input.strip()
            if not text:
                continue

            lowered = text.lower()
            if lowered in {"/exit", "/quit", "exit", "quit"}:
                console.print("Goodbye.")
                break
            if lowered == "/help":
                _print_help(console)
                continue
            if lowered == "/reset":
                session.reset()
                console.print(f"Session cleared. New session id: {session.session_id}")
                continue
            if lowered == "/schema":
                try:
                    if session.schema is None:
                        session.schema = runtime.schema_inspector.introspect()
                    console.print(Panel(session.schema.to_prompt_text(), title="Database Schema"))
                except Exception as exc:
                    console.print(f"[red]Failed to load schema:[/red] {exc}")
                continue

            turn = runtime.agent.ask(text, session)
            render_turn_result(turn, console)
    finally:
        runtime.telemetry.flush()

    return 0


def main() -> None:
    raise SystemExit(run_repl())
