"""A grouped actions update of this repository has several over-long lines (ADR 0032)."""

from __future__ import annotations

from pathlib import Path

import pytest

from check_commit_msg import MAX_BODY_LINE_LENGTH, main, validate_message
from conftest import GitRunner

ACTIONS_MESSAGE = Path(__file__).parent / "data" / "dependabot_actions_commit_message.txt"
DEPENDABOT_EMAIL = "49699333+dependabot[bot]@users.noreply.github.com"
WIDTH_ERROR = "characters; the maximum is 100"


def message() -> str:
    return ACTIONS_MESSAGE.read_text(encoding="utf-8")


def test_fixture_keeps_the_three_long_lines_of_the_real_commit() -> None:
    lines = message().splitlines()
    assert lines[0] == "ci(deps): bump the actions group with 2 updates"
    assert [len(line) for line in lines if len(line) > MAX_BODY_LINE_LENGTH] == [185, 144, 144]


def test_real_message_fails_only_the_width_rule() -> None:
    errors = validate_message(message())
    assert len(errors) == 3
    assert all(WIDTH_ERROR in error for error in errors)
    assert validate_message(message(), check_body_width=False) == []


def test_real_message_passes_in_range_mode_for_dependabot(
    git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(git_repo)
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    git("tag", "base")
    result = git(
        "commit",
        "-q",
        "--allow-empty",
        f"--author=dependabot[bot] <{DEPENDABOT_EMAIL}>",
        "-F",
        str(ACTIONS_MESSAGE),
    )
    assert result.returncode == 0, result.stderr
    assert main(["--range", "base..HEAD"]) == 0


def test_squash_commit_on_main_skips_the_width_rule_too(
    git_repo: Path, git: GitRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # main-commits runs range mode on the squash commit, whose header ends with " (#N)" (ADR 0023).
    header, body = message().split("\n", maxsplit=1)
    squashed = tmp_path / "squash.txt"
    squashed.write_text(f"{header} (#17)\n{body}", encoding="utf-8")
    monkeypatch.chdir(git_repo)
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    git("tag", "base")
    result = git(
        "commit",
        "-q",
        "--allow-empty",
        f"--author=dependabot[bot] <{DEPENDABOT_EMAIL}>",
        "-F",
        str(squashed),
    )
    assert result.returncode == 0, result.stderr
    assert main(["--range", "base..HEAD"]) == 0
