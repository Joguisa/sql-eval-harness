"""Dependabot branch commits are exempt from the length rules only, by author address (ADR 0032)."""

from __future__ import annotations

from pathlib import Path

import pytest

from check_commit_msg import (
    MAX_BODY_LINE_LENGTH,
    is_dependabot_author,
    main,
    validate_message,
)
from conftest import GitRunner

DEPENDABOT_MESSAGE = Path(__file__).parent / "data" / "dependabot_commit_message.txt"
DEPENDABOT_EMAIL = "49699333+dependabot[bot]@users.noreply.github.com"
HUMAN_EMAIL = "person@example.com"
N_TILDE = chr(0x00F1)
LONG_URL = "https://github.com/astral-sh/ruff/compare/" + "x" * 150
LONG_HEADER = "build(deps-dev): bump the dev-tools group across 1 directory with 4 updates"

LOOK_ALIKES = [
    "dependabot[bot]@users.noreply.github.com",
    "+dependabot[bot]@users.noreply.github.com",
    "49699333+dependabot[bot]@users.noreply.github.com.evil.example",
    "evil49699333+dependabot[bot]@users.noreply.github.com",
    "x@49699333+dependabot[bot]@users.noreply.github.com",
    "49699333+dependabot[bot]@users.noreply.github.org",
    "49699333+Dependabot[bot]@users.noreply.github.com",
    "49699333+dependabot[bot]@users.noreply.github.com\n",
    "49699333+dependabot-preview[bot]@users.noreply.github.com",
    "",
]

DEPENDABOT_VIOLATIONS = {
    "non-ASCII character": f"build(deps): bump ruff\n\nUpdates ruff for Espa{N_TILDE}a.",
    "attribution trailer": "build(deps): bump ruff\n\nCo-Authored-By: Someone <s@example.org>",
    "generated with": "build(deps): bump ruff\n\nGenerated with Some Tool",
    "squash header too long": f"{LONG_HEADER} (#16)",
    "header format": "Bump ruff from 0.17.6 to 0.17.7",
    "uppercase description": "build(deps): Bump ruff",
    "missing blank line": "build(deps): bump ruff\nglued body line",
}


@pytest.fixture
def dependabot_message() -> str:
    return DEPENDABOT_MESSAGE.read_text(encoding="utf-8")


def commit(git: GitRunner, tmp_path: Path, message: str, email: str, name: str = "author") -> None:
    message_file = tmp_path / "message.txt"
    message_file.write_bytes(message.encode("utf-8"))
    result = git(
        "commit",
        "-q",
        "--allow-empty",
        f"--author={name} <{email}>",
        "-F",
        str(message_file),
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
def base_commit(git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(git_repo)
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    git("tag", "base")


def test_fixture_is_a_real_dependabot_message_with_a_long_line(dependabot_message: str) -> None:
    lines = dependabot_message.splitlines()
    assert lines[0].startswith("build(deps-dev): bump")
    assert any(len(line) > MAX_BODY_LINE_LENGTH for line in lines)
    assert "Signed-off-by: dependabot[bot]" in dependabot_message


def test_real_dependabot_message_passes_without_the_width_rule(dependabot_message: str) -> None:
    assert validate_message(dependabot_message, check_body_width=False) == []


def test_width_rule_is_on_by_default(dependabot_message: str) -> None:
    assert any("characters; the maximum is 100" in e for e in validate_message(dependabot_message))


def test_dependabot_commit_with_long_lines_passes_in_range_mode(
    git: GitRunner,
    base_commit: None,
    tmp_path: Path,
    dependabot_message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commit(git, tmp_path, dependabot_message, DEPENDABOT_EMAIL, "dependabot[bot]")
    assert main(["--range", "base..HEAD"]) == 0
    assert "checked 1 commit(s)" in capsys.readouterr().out


def test_same_message_from_another_author_still_fails(
    git: GitRunner,
    base_commit: None,
    tmp_path: Path,
    dependabot_message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commit(git, tmp_path, dependabot_message, HUMAN_EMAIL)
    assert main(["--range", "base..HEAD"]) == 1
    assert "characters; the maximum is 100" in capsys.readouterr().err


def test_three_long_lines_of_a_dependabot_commit_pass(
    git: GitRunner, base_commit: None, tmp_path: Path
) -> None:
    message = f"build(deps): bump ruff\n\n{LONG_URL}\n{LONG_URL}\n{LONG_URL}\n"
    commit(git, tmp_path, message, DEPENDABOT_EMAIL, "dependabot[bot]")
    assert main(["--range", "base..HEAD"]) == 0


@pytest.mark.parametrize("email", [email for email in LOOK_ALIKES if email and "\n" not in email])
def test_look_alike_addresses_are_not_exempt(
    git: GitRunner, base_commit: None, tmp_path: Path, email: str
) -> None:
    commit(git, tmp_path, f"build(deps): bump ruff\n\n{LONG_URL}\n", email)
    assert main(["--range", "base..HEAD"]) == 1


@pytest.mark.parametrize(
    "message", DEPENDABOT_VIOLATIONS.values(), ids=DEPENDABOT_VIOLATIONS.keys()
)
def test_dependabot_commit_still_fails_every_other_rule(
    git: GitRunner, base_commit: None, tmp_path: Path, message: str
) -> None:
    commit(git, tmp_path, message, DEPENDABOT_EMAIL, "dependabot[bot]")
    assert main(["--range", "base..HEAD"]) == 1


def test_non_ascii_and_long_line_in_one_dependabot_commit_reports_only_the_ascii_error(
    git: GitRunner,
    base_commit: None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    message = f"build(deps): bump ruff\n\n{LONG_URL}\nEspa{N_TILDE}a\n"
    commit(git, tmp_path, message, DEPENDABOT_EMAIL, "dependabot[bot]")
    assert main(["--range", "base..HEAD"]) == 1
    error = capsys.readouterr().err
    assert "non-ASCII" in error
    assert "characters; the maximum is 100" not in error


def test_committer_identity_does_not_grant_the_exemption(
    git_repo: Path,
    git: GitRunner,
    base_commit: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_COMMITTER_NAME", "dependabot[bot]")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", DEPENDABOT_EMAIL)
    commit(git, tmp_path, f"build(deps): bump ruff\n\n{LONG_URL}\n", HUMAN_EMAIL)
    assert main(["--range", "base..HEAD"]) == 1


def test_mailmap_cannot_turn_a_person_into_the_bot(
    git_repo: Path, git: GitRunner, base_commit: None, tmp_path: Path
) -> None:
    (git_repo / ".mailmap").write_text(
        f"dependabot[bot] <{DEPENDABOT_EMAIL}> <{HUMAN_EMAIL}>\n", encoding="utf-8"
    )
    commit(git, tmp_path, f"build(deps): bump ruff\n\n{LONG_URL}\n", HUMAN_EMAIL)
    assert main(["--range", "base..HEAD"]) == 1


def test_range_mode_judges_each_commit_by_its_own_author(
    git: GitRunner, base_commit: None, tmp_path: Path, dependabot_message: str
) -> None:
    commit(git, tmp_path, dependabot_message, DEPENDABOT_EMAIL, "dependabot[bot]")
    commit(git, tmp_path, f"build(deps): bump ruff\n\n{LONG_URL}\n", HUMAN_EMAIL)
    assert main(["--range", "base..HEAD"]) == 1


def test_long_dependabot_header_without_the_squash_suffix_passes(
    git: GitRunner, base_commit: None, tmp_path: Path
) -> None:
    assert len(LONG_HEADER) == 75
    commit(git, tmp_path, LONG_HEADER, DEPENDABOT_EMAIL, "dependabot[bot]")
    assert main(["--range", "base..HEAD"]) == 0


def test_same_long_header_from_another_author_fails(
    git: GitRunner,
    base_commit: None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commit(git, tmp_path, LONG_HEADER, HUMAN_EMAIL)
    assert main(["--range", "base..HEAD"]) == 1
    assert "header is 75 characters" in capsys.readouterr().err


def test_long_dependabot_squash_header_fails(
    git: GitRunner,
    base_commit: None,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commit(git, tmp_path, f"{LONG_HEADER} (#16)", DEPENDABOT_EMAIL, "dependabot[bot]")
    assert main(["--range", "base..HEAD"]) == 1
    assert "header is 81 characters" in capsys.readouterr().err


def test_exact_dependabot_address_is_recognized() -> None:
    assert is_dependabot_author(DEPENDABOT_EMAIL)
    assert is_dependabot_author("1+dependabot[bot]@users.noreply.github.com")


@pytest.mark.parametrize("email", LOOK_ALIKES)
def test_is_dependabot_author_rejects_look_alikes(email: str) -> None:
    assert not is_dependabot_author(email)


def test_commit_msg_hook_path_never_exempts(tmp_path: Path, dependabot_message: str) -> None:
    message_file = tmp_path / "COMMIT_EDITMSG"
    message_file.write_bytes(dependabot_message.encode("utf-8"))
    assert main([str(message_file)]) == 1
