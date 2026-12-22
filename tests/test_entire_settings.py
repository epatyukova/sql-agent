from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_shared_entire_settings_keep_tracking_and_telemetry_opt_in() -> None:
    settings = json.loads((REPO_ROOT / ".entire" / "settings.json").read_text(encoding="utf-8"))

    assert settings["enabled"] is False
    assert settings["telemetry"] is False
    assert settings["strategy_options"]["push_sessions"] is False


def test_entire_gitignore_keeps_local_developer_settings_untracked() -> None:
    ignored = (REPO_ROOT / ".entire" / ".gitignore").read_text(encoding="utf-8").splitlines()

    assert "settings.local.json" in ignored


def test_readme_documents_trusted_entire_cli_on_path() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "https://docs.entire.com/cli/installation" in readme
    assert "entire version" in readme
    assert "PATH" in readme
    assert "trusted" in readme.lower()


def test_agents_document_entire_trails_as_the_review_path() -> None:
    agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")

    assert "et/clientrescue/sql-agent" in agents
    assert "entire trail create" in agents
    assert "CI backend only" in agents
    assert "confirm" in agents.lower()

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "Entire trails" in readme
    assert "only for CI" in readme

    pr_command = (REPO_ROOT / ".cursor" / "commands" / "pr.md").read_text(encoding="utf-8")
    assert "Entire trail" in pr_command
    assert "only for CI" in pr_command

    protection = (REPO_ROOT / ".github" / "BRANCH_PROTECTION.md").read_text(encoding="utf-8")
    assert "pull request required" in protection
    assert "at least one approval" in protection
    assert "stale approvals dismissed" in protection
    assert "conversations resolved before merge" in protection
    assert "branch protection" in agents.lower()
    assert "explicit authorization" in agents.lower()
    assert "otherwise push the same commits" not in agents
