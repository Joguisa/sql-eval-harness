"""The pull request title leaves room for the squash suffix " (#N)" (ADR 0031)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import check_commit_msg
from check_commit_msg import main, validate_header, validate_message, validate_title
from conftest import GitRunner

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "pre_tool_use.py"
BLOCKED = 2
LONGEST_SQUASH_SUFFIX = " (#9999)"
PR_BODY = (
    "## What\nx\n\n## Why\nx\n\n## How it was tested\nx\n\n## Test changes\nNone.\n\n"
    "## Risk\nx\n\n## Squash message\nx\n"
)


def title_of_length(length: int) -> str:
    prefix = "feat: "
    return prefix + "a" * (length - len(prefix))


def test_title_limit_is_the_header_limit_minus_the_longest_suffix() -> None:
    limit = check_commit_msg.MAX_TITLE_LENGTH
    assert limit + len(LONGEST_SQUASH_SUFFIX) == check_commit_msg.MAX_HEADER_LENGTH


def test_title_at_the_limit_passes_and_stays_a_valid_squash_header() -> None:
    title = title_of_length(check_commit_msg.MAX_TITLE_LENGTH)
    assert validate_title(title) == []
    assert validate_header(title + LONGEST_SQUASH_SUFFIX) == []


@pytest.mark.parametrize(
    "length", range(check_commit_msg.MAX_TITLE_LENGTH + 1, check_commit_msg.MAX_HEADER_LENGTH + 1)
)
def test_title_that_would_overflow_after_the_suffix_fails_before_the_merge(length: int) -> None:
    title = title_of_length(length)
    assert validate_header(title) == []
    assert validate_header(title + LONGEST_SQUASH_SUFFIX) != []
    assert any("squash suffix" in error for error in validate_title(title))


def test_title_over_the_header_limit_reports_one_length_error() -> None:
    errors = validate_title(title_of_length(check_commit_msg.MAX_HEADER_LENGTH + 1))
    assert len(errors) == 1


def test_commit_headers_keep_the_full_header_limit() -> None:
    header = title_of_length(check_commit_msg.MAX_HEADER_LENGTH)
    assert validate_message(header) == []
    assert validate_header(header) == []


def test_title_mode_applies_the_title_limit(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--title", title_of_length(check_commit_msg.MAX_TITLE_LENGTH)]) == 0
    assert main(["--title", title_of_length(check_commit_msg.MAX_TITLE_LENGTH + 1)]) == 1
    assert "squash suffix" in capsys.readouterr().err


@pytest.mark.parametrize("length", [65, 75, 120])
def test_title_length_can_be_ignored(length: int) -> None:
    assert main(["--title", title_of_length(length), "--ignore-title-length"]) == 0


@pytest.mark.parametrize(
    "title",
    ["Bump ruff", "build(deps): Bump " + "a" * 70, "build(deps): bump " + chr(0x00F1) * 70],
)
def test_ignoring_the_length_keeps_every_other_title_rule(title: str) -> None:
    assert main(["--title", title, "--ignore-title-length"]) == 1


def test_ignoring_the_title_length_needs_a_title() -> None:
    with pytest.raises(SystemExit):
        main(["--range", "HEAD..HEAD", "--ignore-title-length"])


@pytest.fixture
def pr_repo(git_repo: Path, git: GitRunner, tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    git("remote", "add", "origin", str(remote))
    git("push", "-q", "origin", "main")
    git("fetch", "-q", "origin")
    git("switch", "-q", "-c", "feat/work")
    return git_repo


def run_pr_create(repo: Path, title: str) -> subprocess.CompletedProcess[str]:
    body = repo / "body.md"
    body.write_text(PR_BODY, encoding="utf-8", newline="\n")
    command = f"gh pr create --title '{title}' --body-file '{body}' --base main"
    payload = {
        "session_id": "test",
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "test"},
        "cwd": str(repo),
    }
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    )


def test_hook_blocks_a_title_that_would_overflow_after_the_suffix(pr_repo: Path) -> None:
    result = run_pr_create(pr_repo, title_of_length(check_commit_msg.MAX_TITLE_LENGTH + 1))
    assert result.returncode == BLOCKED
    assert "squash suffix" in result.stderr


def test_hook_allows_a_title_at_the_limit(pr_repo: Path) -> None:
    result = run_pr_create(pr_repo, title_of_length(check_commit_msg.MAX_TITLE_LENGTH))
    assert result.returncode == 0, result.stderr
