from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


def _load_script(name: str) -> Any:
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_script_{name}", path)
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


def test_review_diff_langfuse_import_scoped_to_src() -> None:
    review_diff = _load_script("review_diff")

    # Non-src files and string literals should not be flagged.
    benign = [
        ("scripts/review_diff.py", 'if "from langfuse" in line or "import langfuse" in line:'),
        ("scripts/harness_telemetry.py", "from langfuse import Langfuse"),
        ("README.md", "Do not use `from langfuse import get_client` directly."),
        ("src/sql_agent/telemetry.py", "from langfuse import get_client"),
    ]
    assert review_diff.review(benign, changed_paths={"tests/test_telemetry.py"}) == []

    # Direct imports in non-telemetry src modules must be flagged.
    findings = review_diff.review(
        [("src/sql_agent/agent.py", "from langfuse import get_client")],
        changed_paths={"src/sql_agent/agent.py", "tests/test_agent.py"},
    )
    assert len(findings) == 1
    assert findings[0].severity == "error"
    assert "telemetry adapter" in findings[0].message


def test_review_diff_secret_finding_does_not_leak_line() -> None:
    review_diff = _load_script("review_diff")
    fake_secret = "sk-lf-" + "a1b2c3d4" * 2
    findings = review_diff.review(
        [("tests/example.py", f'API_KEY = "{fake_secret}"')],
    )
    assert len(findings) == 1
    assert findings[0].severity == "error"
    assert findings[0].line == ""
    assert fake_secret not in findings[0].message


def test_review_diff_sql_patterns_avoid_python_false_positives_and_catch_writes() -> None:
    review_diff = _load_script("review_diff")

    normal_python = [
        ("src/sql_agent/evaluation.py", '"""Do not update or create mutable state."""'),
        ("src/sql_agent/evaluation.py", "eval_obs.update(output={'passed': True})"),
        ("src/sql_agent/telemetry.py", "self._client.create_dataset(name=dataset_name)"),
        ("src/sql_agent/agent.py", "# DELETE FROM example comment"),
    ]
    assert (
        review_diff.review(
            normal_python,
            changed_paths={
                "src/sql_agent/evaluation.py",
                "src/sql_agent/telemetry.py",
                "src/sql_agent/agent.py",
                "tests/test_evaluation.py",
            },
        )
        == []
    )

    risky = [
        ("src/sql_agent/database.py", 'sql = "DELETE FROM payment WHERE payment_id = 1"'),
        ("src/sql_agent/database.py", 'sql = "INSERT INTO payment VALUES (1)"'),
        ("src/sql_agent/database.py", 'sql = "UPDATE payment SET amount = 0"'),
        ("src/sql_agent/database.py", 'sql = "SELECT * FROM payment FOR UPDATE"'),
        ("src/sql_agent/database.py", 'cur.execute(f"SELECT * FROM {table}")'),
    ]
    findings = review_diff.review(
        risky,
        changed_paths={"src/sql_agent/database.py", "tests/test_database.py"},
    )
    assert len(findings) == 5
    assert all(f.severity == "error" for f in findings)


def test_review_diff_warns_on_deletion_only_src_changes_without_tests() -> None:
    review_diff = _load_script("review_diff")
    findings = review_diff.review([], changed_paths={"src/sql_agent/validation.py"})
    assert len(findings) == 1
    assert findings[0].severity == "warning"
    assert "without a test" in findings[0].message


def test_check_staged_blocks_forbidden_paths_and_allows_safe_paths() -> None:
    check_staged = _load_script("check_staged")

    blocked = [
        ".env",
        ".env.local",
        ".coverage",
        ".DS_Store",
        "artifacts/evaluation-live.json",
        ".venv/lib/python3.11/site.py",
        "backups/pagila.dump",
        "../outside.py",
    ]
    findings = check_staged.validate(blocked)
    assert len(findings) == len(blocked)

    allowed = [
        ".env.example",
        "src/sql_agent/agent.py",
        "tests/test_agent.py",
    ]
    assert check_staged.validate(allowed) == []


def test_check_secrets_scan_staged_reads_index_not_working_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    check_secrets = _load_script("check_secrets")

    # Working-tree file is clean, while the staged index blob still contains a secret.
    target = tmp_path / "config.py"
    target.write_text('TOKEN = "clean"\n', encoding="utf-8")
    fake_secret = "sk-lf-" + "deadbeef" * 2

    def _fake_run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        if cmd[:3] == ["git", "diff", "--cached"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=b"config.py\0", stderr=b"")
        if cmd == ["git", "show", ":config.py"]:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=f'TOKEN = "{fake_secret}"\n'.encode(),
                stderr=b"",
            )
        raise AssertionError(f"Unexpected git command: {cmd}")

    monkeypatch.setattr(check_secrets.subprocess, "run", _fake_run)

    findings = check_secrets.scan_staged(tmp_path)
    assert len(findings) == 1
    assert findings[0].startswith("config.py:1: potential Langfuse secret key")
    assert fake_secret not in findings[0]


def test_check_secrets_scans_pem_and_key_files(tmp_path: Path) -> None:
    check_secrets = _load_script("check_secrets")
    pem_file = tmp_path / "server.pem"
    pem_file.write_text("-----BEGIN " + "PRIVATE KEY-----\nabc\n", encoding="utf-8")

    findings = check_secrets.scan_repository(tmp_path)
    assert findings == ["server.pem:1: potential Private key block"]


def test_pre_commit_skips_ruff_without_python_and_runs_with_python(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pre_commit = _load_script("pre_commit")
    commands: list[list[str]] = []

    def _fake_run(command: list[str]) -> int:
        commands.append(command)
        return 0

    monkeypatch.setenv("HARNESS_ARTIFACT_DIR", str(tmp_path))
    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)
    monkeypatch.setattr(pre_commit, "run", _fake_run)
    monkeypatch.setattr(pre_commit, "staged_files", lambda: ["README.md"])
    assert pre_commit.main() == 0
    assert len(commands) == 2
    assert all("ruff" not in cmd for cmd in commands)

    commands.clear()
    monkeypatch.setattr(pre_commit, "staged_files", lambda: ["src/sql_agent/agent.py"])
    assert pre_commit.main() == 0
    assert len(commands) == 4
    assert any("ruff" in cmd and "format" in cmd for cmd in commands)
    assert any("ruff" in cmd and "check" in cmd for cmd in commands)
    assert len(list(tmp_path.glob("harness-*.json"))) == 2


@pytest.mark.parametrize("check_exit_code", [0, 1])
def test_pre_commit_result_is_unaffected_when_telemetry_cannot_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    check_exit_code: int,
) -> None:
    pre_commit = _load_script("pre_commit")
    monkeypatch.setenv("HARNESS_ARTIFACT_DIR", str(tmp_path))
    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)
    monkeypatch.setitem(sys.modules, "harness_telemetry", None)
    monkeypatch.setattr(pre_commit, "run", lambda _command: check_exit_code)
    monkeypatch.setattr(pre_commit, "staged_files", lambda: ["README.md"])

    assert pre_commit.main() == check_exit_code
    assert list(tmp_path.glob("harness-*.json")) == []


def test_git_hooks_use_the_locked_project_interpreter() -> None:
    hooks_dir = SCRIPTS_DIR.parent / ".githooks"
    for hook in ("pre-commit", "pre-push"):
        body = (hooks_dir / hook).read_text(encoding="utf-8")
        assert "uv run --locked --no-sync python scripts/" in body
        assert "python3 " not in body
