"""Run the Claude Code ConfigChange hook as Claude Code does: JSON on stdin, exit code 2 blocks."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "config_change.py"
BLOCKED = 2


def run_hook(raw: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([sys.executable, str(HOOK)], input=raw, capture_output=True, check=False)


def event(source: object) -> bytes:
    payload = {
        "session_id": "test",
        "hook_event_name": "ConfigChange",
        "source": source,
        "file_path": "/repo/.claude/settings.json",
    }
    return json.dumps(payload).encode("utf-8")


@pytest.mark.parametrize("source", ["project_settings", "local_settings"])
def test_guarded_settings_reload_is_blocked(source: str) -> None:
    result = run_hook(event(source))
    assert result.returncode == BLOCKED
    assert b"Restart Claude Code" in result.stderr


@pytest.mark.parametrize("source", ["user_settings", "policy_settings", "skills"])
def test_other_sources_reload(source: str) -> None:
    assert run_hook(event(source)).returncode == 0


@pytest.mark.parametrize(
    "raw",
    [b"", b"not json", b"[]", json.dumps({"hook_event_name": "ConfigChange"}).encode(), event(1)],
)
def test_malformed_input_fails_closed(raw: bytes) -> None:
    assert run_hook(raw).returncode == BLOCKED
