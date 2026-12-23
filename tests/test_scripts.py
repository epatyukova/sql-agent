from __future__ import annotations

import importlib.util
import os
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


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def git_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Git hooks export GIT_DIR, GIT_INDEX_FILE, and similar variables; inheriting them
    # would point these commands at the real repository instead of the temporary one.
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "core.hooksPath", os.devnull)
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    (tmp_path / "README.md").write_text("base\n", encoding="utf-8")
    _git(tmp_path, "add", "README.md")
    _git(tmp_path, "commit", "-q", "-m", "base")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_review_diff_langfuse_import_detection() -> None:
    review_diff = _load_script("review_diff")

    # Rule definitions, prose, adapters, and adapter tests are not production imports.
    benign = [
        ("scripts/review_diff.py", 'if "from langfuse" in line or "import langfuse" in line:'),
        ("scripts/harness_telemetry.py", "from langfuse import Langfuse"),
        ("README.md", "Do not use `from langfuse import get_client` directly."),
        ("src/sql_agent/telemetry.py", "from langfuse import get_client"),
        ("tests/test_harness_telemetry.py", "import langfuse"),
    ]
    assert review_diff.review(benign, changed_paths={"tests/test_telemetry.py"}) == []

    # Direct imports are flagged in any Python module, not only under src/.
    for path in ("src/sql_agent/agent.py", "scripts/report.py"):
        findings = review_diff.review(
            [(path, "from langfuse import get_client")],
            changed_paths={path, "tests/test_agent.py"},
        )
        assert [f.message for f in findings] == [
            "Langfuse must be accessed through the resilient telemetry adapter"
        ]


def test_review_diff_never_prints_a_line_containing_a_secret(
    capsys: pytest.CaptureFixture[str],
) -> None:
    review_diff = _load_script("review_diff")
    fake_secret = "sk-lf-" + "a1b2c3d4" * 2
    # The same line also matches the SQL-write and interpolation rules.
    line = f'cur.execute(f"INSERT INTO t VALUES ({{x}})", key="{fake_secret}")'
    findings = review_diff.review(
        [("src/sql_agent/database.py", line)],
        changed_paths={"src/sql_agent/database.py", "tests/test_database.py"},
    )
    assert {f.message for f in findings} >= {
        "possible hardcoded secret",
        "SQL appears to be interpolated before execution",
    }
    assert all(f.line == "" for f in findings)
    assert all(fake_secret not in f.message for f in findings)


def test_review_diff_sql_patterns_avoid_false_positives_and_catch_writes() -> None:
    review_diff = _load_script("review_diff")

    normal_python = [
        ("src/sql_agent/evaluation.py", '"""Do not update or create mutable state."""'),
        ("src/sql_agent/evaluation.py", "eval_obs.update(output={'passed': True})"),
        ("src/sql_agent/telemetry.py", "self._client.create_dataset(name=dataset_name)"),
        ("src/sql_agent/agent.py", "# DELETE FROM example comment"),
        ("src/sql_agent/agent.py", '"""Call the model, then truncate long output."""'),
        ("src/sql_agent/agent.py", "Do not write INSERT, UPDATE, or DELETE statements."),
        (
            "src/sql_agent/database.py",
            'cur.execute(f"SET LOCAL statement_timeout = {int(self.timeout_ms)}")',
        ),
        ("src/sql_agent/queries.sql", "-- DROP TABLE film is never allowed"),
    ]
    assert (
        review_diff.review(
            normal_python,
            changed_paths={
                "src/sql_agent/evaluation.py",
                "src/sql_agent/telemetry.py",
                "src/sql_agent/agent.py",
                "src/sql_agent/database.py",
                "src/sql_agent/queries.sql",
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
        ("src/sql_agent/database.py", 'sql = "CREATE VIEW v AS SELECT 1"'),
        ("src/sql_agent/database.py", 'sql = "CALL refresh_stats()"'),
        ("src/sql_agent/database.py", 'sql = "DO $$ BEGIN PERFORM 1; END $$"'),
        ("src/sql_agent/database.py", 'sql = "TRUNCATE payment"'),
        ("src/sql_agent/database.py", 'cur.execute(f"SELECT * FROM {table}")'),
        ("src/sql_agent/queries.sql", "DELETE FROM rental;"),
    ]
    findings = review_diff.review(
        risky,
        changed_paths={
            "src/sql_agent/database.py",
            "src/sql_agent/queries.sql",
            "tests/test_database.py",
        },
    )
    assert len(findings) == len(risky)
    assert all(f.severity == "error" for f in findings)


def test_review_diff_flags_read_only_policy_changes_for_explicit_review() -> None:
    review_diff = _load_script("review_diff")
    findings = review_diff.review(
        [("src/sql_agent/validation.py", 'FORBIDDEN = {"DROP TABLE"}')],
        changed_paths={"src/sql_agent/validation.py": "M", "tests/test_validation.py": "M"},
    )
    assert [(f.severity, f.path) for f in findings] == [("warning", "src/sql_agent/validation.py")]

    # Deletion-only changes to the policy module are flagged too.
    findings = review_diff.review([], changed_paths={"src/sql_agent/validation.py": "M"})
    assert any("SQL-safety review" in f.message for f in findings)


def test_review_diff_test_warning_tracks_deletions() -> None:
    review_diff = _load_script("review_diff")

    # Deleting production code without a test change is still a production change.
    findings = review_diff.review([], changed_paths={"src/sql_agent/agent.py": "D"})
    assert [f.message for f in findings] == [
        "production code changed without a test or evaluation change"
    ]

    # Deleting a test does not count as adding test coverage.
    findings = review_diff.review(
        [("src/sql_agent/agent.py", "x = 1")],
        changed_paths={"src/sql_agent/agent.py": "M", "tests/test_agent.py": "D"},
    )
    assert [f.severity for f in findings] == ["warning"]


def test_review_diff_reads_real_git_changes_robustly(git_repo: Path) -> None:
    review_diff = _load_script("review_diff")
    src = git_repo / "src" / "sql_agent"
    src.mkdir(parents=True)
    (src / "agent.py").write_text("x = 1\n", encoding="utf-8")
    (git_repo / "tests").mkdir()
    (git_repo / "tests" / "test_old.py").write_text("def test(): pass\n", encoding="utf-8")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-q", "-m", "seed")
    _git(git_repo, "branch", "base")

    # A non-ASCII filename, an added line that starts with "++", a file that git
    # attributes mark as binary, and a deleted test.
    (src / "módulo.py").write_text('sql = "DELETE FROM film"\n', encoding="utf-8")
    (src / "agent.py").write_text(
        'x = 1\n++y\nsql = "INSERT INTO film VALUES (1)"\n', encoding="utf-8"
    )
    (git_repo / ".gitattributes").write_text("src/sql_agent/agent.py binary\n", encoding="utf-8")
    (git_repo / "tests" / "test_old.py").unlink()
    _git(git_repo, "add", "-A")
    _git(git_repo, "commit", "-q", "-m", "change")

    statuses = review_diff.changed_files("base", "HEAD")
    assert statuses == {
        ".gitattributes": "A",
        "src/sql_agent/agent.py": "M",
        "src/sql_agent/módulo.py": "A",
        "tests/test_old.py": "D",
    }
    additions, unscannable = review_diff.changed_lines("base", "HEAD", statuses)
    assert unscannable == []
    assert ("src/sql_agent/agent.py", "++y") in additions
    assert ("src/sql_agent/agent.py", 'sql = "INSERT INTO film VALUES (1)"') in additions
    assert ("src/sql_agent/módulo.py", 'sql = "DELETE FROM film"') in additions

    findings = review_diff.review(additions, changed_paths=statuses)
    assert {(f.severity, f.path) for f in findings} == {
        ("error", "src/sql_agent/agent.py"),
        ("error", "src/sql_agent/módulo.py"),
        ("warning", "(diff)"),
    }


def _git_out(repo: Path, *args: str | bytes) -> bytes:
    return subprocess.run(
        ["git", "-c", f"core.hooksPath={os.devnull}", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    ).stdout


def test_check_staged_blocks_forbidden_paths_and_allows_safe_paths() -> None:
    check_staged = _load_script("check_staged")
    blocked = [
        ".env",
        ".env.local",
        ".coverage",
        ".DS_Store",
        "notes.swp",
        "artifacts/evaluation-live.json",
        ".venv/lib/python3.11/site.py",
        ".mutmut-cache/data",
        "backups/pagila.dump",
        "../outside.py",
    ]
    assert len(check_staged.validate(blocked)) == len(blocked)
    assert check_staged.validate([".env.example", "src/sql_agent/agent.py"]) == []


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks and raw index paths are POSIX-only")
def test_staged_entries_include_type_changes_and_non_utf8_paths(git_repo: Path) -> None:
    check_staged = _load_script("check_staged")
    (git_repo / "target.py").write_text("x = 1\n", encoding="utf-8")
    (git_repo / "link.py").symlink_to("target.py")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-q", "-m", "symlink")

    (git_repo / "link.py").unlink()
    (git_repo / "link.py").write_text("y = 2\n", encoding="utf-8")
    _git(git_repo, "add", "link.py")
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=git_repo,
        input=b"z = 3\n",
        check=True,
        capture_output=True,
    ).stdout.strip()
    raw_path = b"caf\xe9.py"
    _git_out(git_repo, "update-index", "--add", "--cacheinfo", b"100644," + blob + b"," + raw_path)

    entries = {entry.path: entry for entry in check_staged.staged_entries()}
    assert set(entries) == {"link.py", os.fsdecode(raw_path)}
    assert entries["link.py"].mode == "100644"
    assert check_staged.read_staged_blob(entries["link.py"]) == b"y = 2\n"
    assert check_staged.read_staged_blob(entries[os.fsdecode(raw_path)]) == b"z = 3\n"


def test_check_secrets_scans_staged_blobs_not_the_working_tree(
    git_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    check_secrets = _load_script("check_secrets")
    fake_secret = "sk-lf-" + "deadbeef" * 2
    config = git_repo / "config.py"

    # The secret is only in the staged blob; the working tree was cleaned afterwards.
    config.write_text(f'TOKEN = "{fake_secret}"\n', encoding="utf-8")
    _git(git_repo, "add", "config.py")
    config.write_text('TOKEN = "clean"\n', encoding="utf-8")
    findings = check_secrets.scan_staged(git_repo)
    assert findings == ["config.py:1: potential Langfuse secret key"]
    assert fake_secret not in findings[0]

    # The secret is only in the working tree; the commit itself is clean.
    _git(git_repo, "add", "config.py")
    config.write_text(f'TOKEN = "{fake_secret}"\n', encoding="utf-8")
    assert check_secrets.scan_staged(git_repo) == []


def test_check_secrets_scans_pem_and_key_files(tmp_path: Path) -> None:
    check_secrets = _load_script("check_secrets")
    (tmp_path / "server.pem").write_text(
        "-----BEGIN " + "PRIVATE KEY-----\nabc\n", encoding="utf-8"
    )
    (tmp_path / "public.pem").write_text("-----BEGIN PUBLIC KEY-----\nabc\n", encoding="utf-8")
    assert check_secrets.scan_repository(tmp_path) == ["server.pem:1: potential Private key block"]


def test_pre_commit_lints_staged_content_not_the_working_tree(
    git_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pre_commit = _load_script("pre_commit")
    monkeypatch.setenv("HARNESS_TELEMETRY", "0")
    monkeypatch.setattr(pre_commit, "RUFF", [sys.executable, "-m", "ruff"])
    real_run = pre_commit.run

    def _run(command: list[str], *, stdin: bytes | None = None) -> int:
        if command[1].startswith("scripts/"):
            return 0
        return int(real_run(command, stdin=stdin))

    monkeypatch.setattr(pre_commit, "run", _run)
    module = git_repo / "-dash.py"

    # A lint error that is only staged must block the commit, even for a dash-prefixed name.
    module.write_text("import os\n", encoding="utf-8")
    _git(git_repo, "add", "--", "-dash.py")
    module.write_text("x = 1\n", encoding="utf-8")
    assert pre_commit.main() != 0

    # A lint error that is only in the working tree must not block a clean staged change.
    _git(git_repo, "add", "--", "-dash.py")
    module.write_text("import os\n", encoding="utf-8")
    assert pre_commit.main() == 0


def test_pre_commit_skips_ruff_when_no_python_is_staged(
    git_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pre_commit = _load_script("pre_commit")
    commands: list[list[str]] = []

    def _run(command: list[str], *, stdin: bytes | None = None) -> int:
        commands.append(command)
        return 0

    artifacts = git_repo / "harness-artifacts"
    monkeypatch.setenv("HARNESS_ARTIFACT_DIR", str(artifacts))
    monkeypatch.delenv("HARNESS_TELEMETRY", raising=False)
    monkeypatch.setattr(pre_commit, "run", _run)
    (git_repo / "notes.md").write_text("hello\n", encoding="utf-8")
    _git(git_repo, "add", "notes.md")
    assert pre_commit.main() == 0
    assert len(commands) == 2
    assert all("ruff" not in " ".join(command) for command in commands)
    assert len(list(artifacts.glob("harness-*.json"))) == 1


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
    monkeypatch.setattr(pre_commit, "run", lambda _command, **_: check_exit_code)
    monkeypatch.setattr(pre_commit, "staged_entries", lambda: [])

    assert pre_commit.main() == check_exit_code
    assert list(tmp_path.glob("harness-*.json")) == []


def test_git_hooks_use_the_locked_project_interpreter() -> None:
    hooks_dir = SCRIPTS_DIR.parent / ".githooks"
    for hook in ("pre-commit", "pre-push"):
        body = (hooks_dir / hook).read_text(encoding="utf-8")
        assert "uv run --locked --no-sync python scripts/" in body
        assert "python3 " not in body


def test_git_repo_setup_isolates_commits_from_default_and_project_hooks(
    git_repo: Path,
) -> None:
    hook = git_repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho test repo ran a git hook >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    project_hooks = git_repo / ".githooks"
    project_hooks.mkdir()
    project_hook = project_hooks / "pre-commit"
    project_hook.write_text(
        "#!/bin/sh\necho test repo ran a project hook >&2\nexit 1\n",
        encoding="utf-8",
    )
    project_hook.chmod(0o755)
    (git_repo / "after-setup.txt").write_text("ok\n", encoding="utf-8")
    _git(git_repo, "add", "after-setup.txt")
    _git(git_repo, "commit", "-q", "-m", "hooks-disabled")
