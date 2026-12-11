"""Contract test: the formatter hook is registered for edits and can never block (ADR 0012)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def formatter_hook() -> dict[str, Any]:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    (entry,) = settings["hooks"]["PostToolUse"]
    assert set(entry["matcher"].split("|")) == {"Edit", "Write"}
    (hook,) = entry["hooks"]
    assert isinstance(hook, dict)
    return hook


def test_formatter_hook_runs_the_post_tool_use_script() -> None:
    hook = formatter_hook()
    assert hook["type"] == "command"
    assert hook["command"] == "uv"
    assert "--frozen" in hook["args"]
    script = hook["args"][-1].replace("${CLAUDE_PROJECT_DIR}", str(ROOT))
    assert Path(script).name == "post_tool_use.py"
    assert Path(script).is_file()


def test_formatter_hook_failure_never_blocks() -> None:
    hook = formatter_hook()
    assert hook["onFailure"] == "continue"
    assert hook["timeout"] == 60
