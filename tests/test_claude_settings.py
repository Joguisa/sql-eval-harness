"""Contract test: the Claude Code settings keep every guardrail the repository relies on."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ROOT / ".claude" / "settings.json"

REQUIRED_DENY_PATTERNS = (
    "git push * main",
    "git push * main *",
    "git push *:main",
    "git push *:main *",
    "git push *refs/heads/main*",
    "git push *--force*",
    "git push -f *",
    "git push * -f",
    "git push * -f *",
    "git push * +*",
    "git push *--mirror*",
    "*--no-verify*",
    "git commit * -n",
    "git commit * -n *",
    "git tag *",
    "git push *--tags*",
    "git push *--follow-tags*",
    "git push *refs/tags/*",
    "gh release *",
    "gh pr merge *",
    "gh pr edit *",
    "gh repo edit *",
    "gh repo delete *",
    "gh api *-X *",
    "gh api *--method*",
)


@pytest.fixture(scope="module")
def settings() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(SETTINGS.read_text(encoding="utf-8"))
    return data


def test_attribution_is_disabled(settings: dict[str, Any]) -> None:
    assert settings["attribution"] == {"commit": "", "pr": "", "sessionUrl": False}
    assert "includeCoAuthoredBy" not in settings


def test_bypass_permissions_mode_is_disabled(settings: dict[str, Any]) -> None:
    assert settings["permissions"]["disableBypassPermissionsMode"] == "disable"


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("pattern", REQUIRED_DENY_PATTERNS)
def test_deny_rule_exists_for_each_shell_tool(
    settings: dict[str, Any], tool: str, pattern: str
) -> None:
    # A scoped Bash rule without a PowerShell twin silently disables the PowerShell tool.
    assert f"{tool}({pattern})" in settings["permissions"]["deny"]


def test_no_allow_rule_reopens_a_denied_command(settings: dict[str, Any]) -> None:
    assert settings["permissions"].get("allow", []) == []


def test_pre_tool_use_hook_guards_both_shells(settings: dict[str, Any]) -> None:
    entries = settings["hooks"]["PreToolUse"]
    guard = next(entry for entry in entries if entry["matcher"] == "Bash|PowerShell")
    (hook,) = guard["hooks"]
    assert hook["type"] == "command"
    assert hook["onFailure"] == "block"
    assert "if" not in hook, "an if filter would hide wrapped and compound commands"
    script = hook["args"][-1].replace("${CLAUDE_PROJECT_DIR}", str(ROOT))
    assert Path(script).is_file()
    assert Path(script).name == "pre_tool_use.py"


GUARDRAIL_ASK_RULES = (
    "Edit(/.claude/settings.json)",
    "Edit(/.claude/settings.local.json)",
    "Edit(/.claude/hooks/**)",
    "Edit(/.git/**)",
    "Edit(/scripts/check_*.py)",
)


@pytest.mark.parametrize("rule", GUARDRAIL_ASK_RULES)
def test_editing_guardrail_files_asks(settings: dict[str, Any], rule: str) -> None:
    # A path-based ask rule also prompts in auto mode, where protected paths go to the classifier.
    assert rule in settings["permissions"]["ask"]


def test_hooks_are_not_disabled(settings: dict[str, Any]) -> None:
    assert settings["disableAllHooks"] is False


def test_secrets_files_are_unreadable_except_the_example(settings: dict[str, Any]) -> None:
    deny = settings["permissions"]["deny"]
    # A '!' carve-out applies only to bare or './' rules listed before it in the same list; an
    # allow rule could not reopen a denied path.
    assert deny.index("Read(.env)") < deny.index("Read(!.env.example)")
    assert deny.index("Read(.env.*)") < deny.index("Read(!.env.example)")


def test_config_change_hook_blocks_settings_reloads(settings: dict[str, Any]) -> None:
    (entry,) = settings["hooks"]["ConfigChange"]
    assert set(entry["matcher"].split("|")) == {"project_settings", "local_settings"}
    (hook,) = entry["hooks"]
    assert hook["onFailure"] == "block"
    script = hook["args"][-1].replace("${CLAUDE_PROJECT_DIR}", str(ROOT))
    assert Path(script).name == "config_change.py"
    assert Path(script).is_file()
