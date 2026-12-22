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
