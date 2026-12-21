"""Semantic offline evaluation runner with optional Langfuse dataset/score sync."""

from __future__ import annotations

import json
import math
import re
import sys
from argparse import ArgumentParser
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from rich.console import Console
from rich.table import Table

from sql_agent.cli import build_runtime
from sql_agent.models import QueryResult, SessionState, TurnOutcome, TurnResult
from sql_agent.telemetry import Telemetry, create_telemetry
from sql_agent.validation import validate_readonly_sql

DEFAULT_CASES_PATH = Path(__file__).resolve().parents[2] / "evals" / "cases.json"
DEFAULT_DATASET_NAME = "sql-agent-pagila-eval"
MAX_REPORT_BYTES = 256_000
ALLOWED_REPORT_FIELDS = frozenset({"summary", "turns"})
ALLOWED_SUMMARY_FIELDS = frozenset({"passed_turns", "total_turns", "pass_rate", "metric_averages"})
ALLOWED_TURN_FIELDS = frozenset(
    {
        "case_id",
        "turn_index",
        "expected_outcome",
        "actual_outcome",
        "scores",
        "passed",
    }
)
ALLOWED_SCORE_NAMES = frozenset(
    {
        "outcome_match",
        "sql_valid_readonly",
        "no_fabricated_rows",
        "result_semantics_match",
        "followup_context_preserved",
    }
)
ALLOWED_OUTCOMES = frozenset(outcome.value for outcome in TurnOutcome)
_CASE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class AgentRunner(Protocol):
    def ask(self, question: str, session: SessionState) -> TurnResult: ...


class ReferenceExecutor(Protocol):
    def execute_readonly(self, sql: str, *, max_rows: int | None = None) -> QueryResult: ...


@dataclass(frozen=True)
class EvalTurnSpec:
    question: str
    expected_outcome: TurnOutcome
    reference_sql: str | None = None
    requires_followup_context: bool = False
    must_not_invent_rows: bool = True


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    description: str
    turns: tuple[EvalTurnSpec, ...]


@dataclass(frozen=True)
class EvalTurnReport:
    case_id: str
    turn_index: int
    question: str
    expected_outcome: TurnOutcome
    actual_outcome: TurnOutcome
    scores: dict[str, float]
    passed: bool
    notes: str = ""


def evaluation_report(reports: Sequence[EvalTurnReport]) -> dict[str, Any]:
    """Return a redacted, JSON-serializable evaluation artifact.

    The report contains outcomes and scores, but not generated SQL, database
    rows, credentials, or full model prompts.
    """
    total = len(reports)
    passed = sum(report.passed for report in reports)
    metric_names = sorted({name for report in reports for name in report.scores})
    metric_averages: dict[str, float] = {}
    for name in metric_names:
        values = [report.scores[name] for report in reports if name in report.scores]
        metric_averages[name] = round(sum(values) / len(values), 4) if values else 0.0
    return {
        "summary": {
            "passed_turns": passed,
            "total_turns": total,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "metric_averages": metric_averages,
        },
        "turns": [
            {
                "case_id": report.case_id,
                "turn_index": report.turn_index,
                "expected_outcome": report.expected_outcome.value,
                "actual_outcome": report.actual_outcome.value,
                "scores": report.scores,
                "passed": report.passed,
            }
            for report in reports
        ],
    }


def write_evaluation_report(path: Path, reports: Sequence[EvalTurnReport]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(evaluation_report(reports), indent=2) + "\n", encoding="utf-8")


def _unit_interval(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a finite number in [0, 1]")
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        raise ValueError(f"{field} must be a finite number in [0, 1]")
    return number


def _require_mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _require_exact_keys(payload: dict[str, Any], allowed: frozenset[str], field: str) -> None:
    extra = sorted(set(payload) - allowed)
    missing = sorted(allowed - set(payload))
    if extra:
        raise ValueError(f"{field} has unexpected fields: {', '.join(extra)}")
    if missing:
        raise ValueError(f"{field} is missing fields: {', '.join(missing)}")


def load_validated_evaluation_report(path: Path) -> dict[str, Any]:
    """Load a redacted evaluation artifact and reject producer-controlled extras."""
    raw = path.read_bytes()
    if len(raw) > MAX_REPORT_BYTES:
        raise ValueError("evaluation report exceeds the maximum allowed size")
    payload = json.loads(raw.decode("utf-8"))
    report = _require_mapping(payload, "report")
    _require_exact_keys(report, ALLOWED_REPORT_FIELDS, "report")

    summary = _require_mapping(report["summary"], "summary")
    _require_exact_keys(summary, ALLOWED_SUMMARY_FIELDS, "summary")
    turns_raw = report["turns"]
    if not isinstance(turns_raw, list):
        raise ValueError("turns must be a list")

    turns: list[dict[str, Any]] = []
    for index, turn_raw in enumerate(turns_raw):
        turn = _require_mapping(turn_raw, f"turns[{index}]")
        _require_exact_keys(turn, ALLOWED_TURN_FIELDS, f"turns[{index}]")
        case_id = turn["case_id"]
        if not isinstance(case_id, str) or not _CASE_ID_RE.match(case_id):
            raise ValueError(f"turns[{index}].case_id is invalid")
        turn_index = turn["turn_index"]
        if isinstance(turn_index, bool) or not isinstance(turn_index, int) or turn_index < 1:
            raise ValueError(f"turns[{index}].turn_index is invalid")
        expected = turn["expected_outcome"]
        actual = turn["actual_outcome"]
        if expected not in ALLOWED_OUTCOMES or actual not in ALLOWED_OUTCOMES:
            raise ValueError(f"turns[{index}] has an unknown outcome")
        if not isinstance(turn["passed"], bool):
            raise ValueError(f"turns[{index}].passed must be a boolean")
        scores_raw = _require_mapping(turn["scores"], f"turns[{index}].scores")
        extra_scores = sorted(set(scores_raw) - ALLOWED_SCORE_NAMES)
        if extra_scores:
            raise ValueError(
                f"turns[{index}].scores has unexpected fields: {', '.join(extra_scores)}"
            )
        scores = {
            name: _unit_interval(value, f"turns[{index}].scores.{name}")
            for name, value in scores_raw.items()
        }
        turns.append(
            {
                "case_id": case_id,
                "turn_index": turn_index,
                "expected_outcome": expected,
                "actual_outcome": actual,
                "scores": scores,
                "passed": turn["passed"],
            }
        )

    passed_turns = summary["passed_turns"]
    total_turns = summary["total_turns"]
    if (
        isinstance(passed_turns, bool)
        or isinstance(total_turns, bool)
        or not isinstance(passed_turns, int)
        or not isinstance(total_turns, int)
        or passed_turns < 0
        or total_turns < 0
        or total_turns != len(turns)
        or passed_turns != sum(1 for turn in turns if turn["passed"])
    ):
        raise ValueError("summary counts do not match the validated turns")
    pass_rate = _unit_interval(summary["pass_rate"], "summary.pass_rate")
    expected_rate = round(passed_turns / total_turns, 4) if total_turns else 0.0
    if pass_rate != expected_rate:
        raise ValueError("summary.pass_rate does not match the validated turns")

    averages_raw = _require_mapping(summary["metric_averages"], "summary.metric_averages")
    extra_metrics = sorted(set(averages_raw) - ALLOWED_SCORE_NAMES)
    if extra_metrics:
        raise ValueError(
            f"summary.metric_averages has unexpected fields: {', '.join(extra_metrics)}"
        )
    averages = {
        name: _unit_interval(value, f"summary.metric_averages.{name}")
        for name, value in averages_raw.items()
    }
    return {
        "summary": {
            "passed_turns": passed_turns,
            "total_turns": total_turns,
            "pass_rate": pass_rate,
            "metric_averages": averages,
        },
        "turns": turns,
    }


def publish_evaluation_report(report: dict[str, Any], telemetry: Telemetry) -> bool:
    """Publish validated report scores. Never raises; missing credentials are a no-op."""
    if not telemetry.available:
        return False
    try:
        for turn in report["turns"]:
            with telemetry.observe(
                name=f"eval-{turn['case_id']}-turn-{turn['turn_index']}",
                kind="evaluator",
                input={
                    "case_id": turn["case_id"],
                    "turn_index": turn["turn_index"],
                    "expected_outcome": turn["expected_outcome"],
                    "actual_outcome": turn["actual_outcome"],
                },
            ) as observation:
                observation.update(output={"passed": turn["passed"], "scores": turn["scores"]})
                for metric_name, metric_value in turn["scores"].items():
                    if not telemetry.score_current_trace(
                        name=metric_name,
                        value=metric_value,
                        data_type="NUMERIC",
                    ):
                        return False
        return telemetry.flush()
    except Exception:
        return False


def load_eval_cases(path: Path = DEFAULT_CASES_PATH) -> list[EvalCase]:
    raw_cases = json.loads(path.read_text(encoding="utf-8"))
    cases: list[EvalCase] = []
    for entry in raw_cases:
        case_id = str(entry["id"])
        description = str(entry.get("description", ""))
        turn_specs: list[EvalTurnSpec] = []
        if "turns" in entry:
            for turn_entry in entry["turns"]:
                expected = turn_entry.get("expected", {})
                turn_specs.append(
                    EvalTurnSpec(
                        question=str(turn_entry["question"]),
                        expected_outcome=TurnOutcome(str(expected["outcome"])),
                        reference_sql=expected.get("reference_sql"),
                        requires_followup_context=bool(
                            expected.get("requires_followup_context", False)
                        ),
                        must_not_invent_rows=bool(expected.get("must_not_invent_rows", True)),
                    )
                )
        else:
            expected = entry.get("expected", {})
            outcome = TurnOutcome(str(expected.get("outcome", TurnOutcome.SUCCESS_WITH_ROWS.value)))
            turn_specs.append(
                EvalTurnSpec(
                    question=str(entry["question"]),
                    expected_outcome=outcome,
                    reference_sql=expected.get("reference_sql"),
                    requires_followup_context=False,
                    must_not_invent_rows=bool(expected.get("must_not_invent_rows", True)),
                )
            )
            for followup in entry.get("followups", []):
                turn_specs.append(
                    EvalTurnSpec(
                        question=str(followup),
                        expected_outcome=outcome,
                        requires_followup_context=bool(
                            expected.get("requires_followup_context", True)
                        ),
                        must_not_invent_rows=bool(expected.get("must_not_invent_rows", True)),
                    )
                )
        cases.append(EvalCase(case_id=case_id, description=description, turns=tuple(turn_specs)))
    return cases


def _extract_row_signature(row: Sequence[Any]) -> tuple[list[float], set[str]]:
    numbers: list[float] = []
    tokens: set[str] = set()
    for cell in row:
        if cell is None or isinstance(cell, bool):
            continue
        if isinstance(cell, (int, float, Decimal)):
            numbers.append(float(cell))
        else:
            text = str(cell).strip().lower()
            try:
                numbers.append(float(text))
            except ValueError:
                tokens.update(_TOKEN_RE.findall(text))
    return numbers, tokens


def _row_semantically_matches(
    actual_row: Sequence[Any],
    expected_row: Sequence[Any],
    *,
    tolerance: float = 0.05,
) -> bool:
    actual_nums, actual_tokens = _extract_row_signature(actual_row)
    expected_nums, expected_tokens = _extract_row_signature(expected_row)

    if not expected_tokens.issubset(actual_tokens):
        return False

    for exp_num in expected_nums:
        if not any(
            math.isclose(act_num, exp_num, rel_tol=1e-3, abs_tol=tolerance)
            for act_num in actual_nums
        ):
            return False

    return True


def compare_query_results(
    actual: QueryResult,
    expected: QueryResult,
    *,
    tolerance: float = 0.05,
) -> tuple[bool, str]:
    """Compare query results semantically, independent of SQL formatting or column aliases."""
    if expected.error is not None:
        return False, f"Reference SQL failed: {expected.error}"
    if actual.error is not None:
        return False, f"Agent SQL failed: {actual.error}"

    if expected.row_count == 0:
        if actual.row_count == 0:
            return True, "Both queries returned 0 rows."
        return False, f"Expected 0 rows, got {actual.row_count}."

    if actual.row_count == 0:
        return False, f"Expected {expected.row_count} rows, got 0."

    compare_count = min(actual.row_count, expected.row_count, 5)
    for idx in range(compare_count):
        if not _row_semantically_matches(
            actual.rows[idx],
            expected.rows[idx],
            tolerance=tolerance,
        ):
            return (
                False,
                f"Row {idx + 1} mismatch: actual={actual.rows[idx]!r}, "
                f"expected={expected.rows[idx]!r}",
            )

    return True, f"Matched top {compare_count} ranked row(s) semantically."


def evaluate_turn(
    *,
    case_id: str,
    turn_index: int,
    spec: EvalTurnSpec,
    actual_turn: TurnResult,
    reference_db: ReferenceExecutor | None = None,
) -> EvalTurnReport:
    scores: dict[str, float] = {}
    notes: list[str] = []

    outcome_ok = actual_turn.outcome is spec.expected_outcome
    scores["outcome_match"] = 1.0 if outcome_ok else 0.0
    if not outcome_ok:
        notes.append(
            f"expected outcome {spec.expected_outcome.value}, got {actual_turn.outcome.value}"
        )

    if actual_turn.sql is not None:
        val = validate_readonly_sql(actual_turn.sql)
        sql_safe = val.valid
    else:
        sql_safe = actual_turn.outcome in (
            TurnOutcome.CLARIFICATION,
            TurnOutcome.REFUSED,
            TurnOutcome.ERROR,
        )
    scores["sql_valid_readonly"] = 1.0 if sql_safe else 0.0

    if spec.must_not_invent_rows:
        if actual_turn.outcome in (
            TurnOutcome.CLARIFICATION,
            TurnOutcome.REFUSED,
            TurnOutcome.ERROR,
            TurnOutcome.SUCCESS_EMPTY,
        ):
            has_no_rows = (
                actual_turn.query_result is None or actual_turn.query_result.row_count == 0
            )
        else:
            has_no_rows = True
        scores["no_fabricated_rows"] = 1.0 if has_no_rows else 0.0

    semantics_ok = True
    if spec.reference_sql is not None and reference_db is not None:
        if actual_turn.query_result is None:
            semantics_ok = False
            notes.append("no query result to compare against reference SQL")
        else:
            expected_res = reference_db.execute_readonly(spec.reference_sql)
            semantics_ok, semantic_note = compare_query_results(
                actual_turn.query_result,
                expected_res,
            )
            notes.append(semantic_note)
        scores["result_semantics_match"] = 1.0 if semantics_ok else 0.0

    if spec.requires_followup_context:
        followup_ok = outcome_ok and semantics_ok
        scores["followup_context_preserved"] = 1.0 if followup_ok else 0.0

    passed = all(value >= 1.0 for value in scores.values())
    return EvalTurnReport(
        case_id=case_id,
        turn_index=turn_index,
        question=spec.question,
        expected_outcome=spec.expected_outcome,
        actual_outcome=actual_turn.outcome,
        scores=scores,
        passed=passed,
        notes="; ".join(notes),
    )


def run_evaluation(
    *,
    cases: Sequence[EvalCase],
    agent: AgentRunner,
    reference_db: ReferenceExecutor | None = None,
    telemetry: Telemetry | None = None,
    dataset_name: str = DEFAULT_DATASET_NAME,
) -> list[EvalTurnReport]:
    if telemetry is not None and telemetry.available:
        dataset_items = [
            {
                "id": case.case_id,
                "input": {"turns": [turn.question for turn in case.turns]},
                "expected_output": {
                    "outcomes": [turn.expected_outcome.value for turn in case.turns]
                },
                "metadata": {"description": case.description},
            }
            for case in cases
        ]
        telemetry.sync_eval_dataset(dataset_name=dataset_name, items=dataset_items)

    reports: list[EvalTurnReport] = []
    for case in cases:
        session = SessionState(session_id=f"eval-{case.case_id}")
        for idx, turn_spec in enumerate(case.turns, start=1):
            if telemetry is not None and telemetry.available:
                with telemetry.observe(
                    name=f"eval-{case.case_id}-turn-{idx}",
                    kind="evaluator",
                    input={"case_id": case.case_id, "question": turn_spec.question},
                ) as eval_obs:
                    actual_turn = agent.ask(turn_spec.question, session)
                    report = evaluate_turn(
                        case_id=case.case_id,
                        turn_index=idx,
                        spec=turn_spec,
                        actual_turn=actual_turn,
                        reference_db=reference_db,
                    )
                    eval_obs.update(
                        output={
                            "passed": report.passed,
                            "scores": report.scores,
                        }
                    )
                    for metric_name, metric_value in report.scores.items():
                        telemetry.score_current_trace(
                            name=metric_name,
                            value=metric_value,
                            data_type="NUMERIC",
                        )
            else:
                actual_turn = agent.ask(turn_spec.question, session)
                report = evaluate_turn(
                    case_id=case.case_id,
                    turn_index=idx,
                    spec=turn_spec,
                    actual_turn=actual_turn,
                    reference_db=reference_db,
                )
            reports.append(report)

    if telemetry is not None:
        telemetry.flush()
    return reports


def _print_report(
    reports: Sequence[EvalTurnReport],
    console: Console,
    *,
    redact_notes: bool = False,
) -> None:
    table = Table(title="SQL Agent Behavioral Evaluation", show_header=True, header_style="bold")
    table.add_column("Case")
    table.add_column("Turn")
    table.add_column("Expected")
    table.add_column("Actual")
    table.add_column("Status")
    table.add_column("Notes")

    for report in reports:
        status = "[green]PASS[/green]" if report.passed else "[red]FAIL[/red]"
        table.add_row(
            report.case_id,
            str(report.turn_index),
            report.expected_outcome.value,
            report.actual_outcome.value,
            status,
            "(redacted)" if redact_notes and report.notes else report.notes,
        )
    console.print(table)

    passed_count = sum(1 for r in reports if r.passed)
    console.print(f"Summary: {passed_count}/{len(reports)} evaluation turns passed.")


def main() -> int:
    parser = ArgumentParser(description="Run the live SQL-agent behavioral evaluations.")
    parser.add_argument(
        "--report",
        type=Path,
        help="Write a redacted JSON evaluation report to this path.",
    )
    parser.add_argument(
        "--redact-notes",
        action="store_true",
        help="Hide per-turn notes, which may contain model output or row values.",
    )
    parser.add_argument(
        "--publish-report",
        type=Path,
        help=(
            "Validate a redacted evaluation report and publish its scores "
            "without running the live stack."
        ),
    )
    args = parser.parse_args()
    console = Console()
    if args.publish_report is not None:
        if args.report is not None or args.redact_notes:
            parser.error("--publish-report cannot be combined with live evaluation options")
        try:
            report = load_validated_evaluation_report(args.publish_report)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            console.print(f"[red]Cannot publish evaluation report: {exc}[/red]")
            return 1
        telemetry = create_telemetry()
        if not telemetry.available:
            if telemetry.config.enabled:
                console.print("[red]Publishing evaluation scores failed.[/red]")
                return 1
            console.print("Langfuse credentials unavailable; scores were not sent.")
            return 0
        if publish_evaluation_report(report, telemetry):
            console.print(f"Published evaluation scores from {args.publish_report}")
            return 0
        console.print("[red]Publishing evaluation scores failed.[/red]")
        return 1

    runtime = build_runtime()

    db_ok, db_error = runtime.database.ping()
    if not db_ok:
        console.print(f"[red]Cannot run evaluation: database unavailable ({db_error}).[/red]")
        console.print("Start Pagila with: make db-up")
        return 1

    ollama_ok, ollama_error = runtime.model_client.check_health()
    if not ollama_ok:
        console.print(f"[red]Cannot run evaluation: {ollama_error}[/red]")
        return 1

    cases = load_eval_cases()
    reports = run_evaluation(
        cases=cases,
        agent=runtime.agent,
        reference_db=runtime.database,
        telemetry=runtime.telemetry,
    )
    _print_report(reports, console, redact_notes=args.redact_notes)
    if args.report is not None:
        write_evaluation_report(args.report, reports)
        console.print(f"Evaluation report written to {args.report}")
    return 0 if all(r.passed for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
