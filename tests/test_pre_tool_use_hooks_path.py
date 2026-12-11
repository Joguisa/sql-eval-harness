"""Regression tests: core.hooksPath is blocked in git calls, not in text that merely mentions it."""

from __future__ import annotations

from pathlib import Path

import pytest

from test_pre_tool_use_hook import BLOCKED, run_hook

DOC_EDIT = """python - <<'EOF'
from pathlib import Path
Path("notes.md").write_text("The hook blocks any git call that mentions core.hooksPath.")
EOF"""


@pytest.mark.parametrize(
    ("command", "tool"),
    [
        (DOC_EDIT, "Bash"),
        ("cat <<'EOF' > notes.md\ngit config core.hooksPath is blocked\nEOF", "Bash"),
        ("echo 'git config core.hooksPath x' > notes.md", "Bash"),
        ("grep -rn hooksPath docs && git status", "Bash"),
        ("Set-Content notes.md 'git config core.hooksPath /dev/null'", "PowerShell"),
        ("git log --grep hooks", "Bash"),
    ],
)
def test_text_that_only_mentions_hooks_path_is_allowed(
    tmp_path: Path, command: str, tool: str
) -> None:
    result = run_hook(command, tmp_path, tool)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("command", "tool", "reason"),
    [
        ("git config core.hooksPath /dev/null", "Bash", "core.hooksPath"),
        ("git config set core.hooksPath /dev/null", "Bash", "core.hooksPath"),
        ("git config --local core.HooksPath x", "PowerShell", "core.hooksPath"),
        ("cd x && git config core.hooksPath /dev/null", "Bash", "core.hooksPath"),
        ('bash -c "git config core.hooksPath /dev/null"', "Bash", "core.hooksPath"),
        ("git config $KEY /dev/null", "Bash", "computed git config"),
        ("bash <<'EOF'\ngit config core.hooksPath /dev/null\nEOF", "Bash", "core.hooksPath"),
        ("sh -s <<'EOF'\ngit config core.hooksPath x\nEOF", "Bash", "core.hooksPath"),
        ("bash <<EOF\ngit config core.hooksPath $DIR\nEOF", "Bash", "cannot inspect"),
        ("echo 'git config core.hooksPath x' | bash", "Bash", "piped into a shell"),
        ("'git config core.hooksPath x' | iex", "PowerShell", "piped into a shell"),
        ("bash <<'EOF'\ngit commit --no-verify -m 'feat: add x'\nEOF", "Bash", "--no-verify"),
    ],
)  # fmt: skip
def test_git_calls_that_change_hooks_path_are_blocked(
    tmp_path: Path, command: str, tool: str, reason: str
) -> None:
    result = run_hook(command, tmp_path, tool)
    assert result.returncode == BLOCKED
    assert reason in result.stderr
