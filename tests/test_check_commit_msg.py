from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

import check_commit_msg
from check_commit_msg import (
    SCISSORS_LINE,
    main,
    strip_git_comments,
    validate_header,
    validate_hook_message,
    validate_message,
)
from conftest import GitRunner

ROCKET = chr(0x1F680)
SPARKLES = chr(0x2728)
E_ACUTE = chr(0x00E9)
N_TILDE = chr(0x00F1)

VALID_MESSAGES = [
    "feat: add resume support to the runner",
    "fix(parser): handle empty input",
    "refactor(core)!: split the runner into stages",
    "docs: describe the release process",
    "chore(deps): bump ruff",
    "ci: cache uv downloads",
    "build: pin just through uv",
    "perf: avoid quadratic scan of tracked files",
    "test: cover the range mode",
    "feat: drop python 3.11\n\nBREAKING CHANGE: python 3.12 is now the minimum version",
    "feat: drop legacy flag\n\nBREAKING-CHANGE: the --legacy flag is gone",
    "fix: close the file handle\n\nThe handle leaked on Windows and locked the file.",
    "fix: process the queue in order\n\nRefs: #12",
    "docs: explain codegen\n\nThe client is generated with protoc; edit the .proto file.",
]

INVALID_MESSAGES = {
    "emoji in header": f"feat: add launch button {ROCKET}",
    "emoji in body": f"feat: add launch button\n\nShips it {SPARKLES}",
    "spanish accent": f"feat: a{N_TILDE}adir soporte de configuraci{E_ACUTE}n",
    "co-author trailer": "feat: add runner\n\nCo-Authored-By: Someone <someone@example.com>",
    "co-author lowercase": "feat: add runner\n\nco-authored-by: Someone <someone@example.com>",
    "generated with": "feat: add runner\n\nGenerated with Some Tool",
    "generated-by trailer": "feat: add runner\n\nGenerated-by: some-tool",
    "header too long": "feat: " + "a" * 67,
    "unknown type": "feature: add runner",
    "missing type": "add runner",
    "missing space after colon": "feat:add runner",
    "uppercase description": "feat: Add runner",
    "trailing period": "feat: add runner.",
    "past tense": "fix: fixed the runner",
    "third person": "feat: adds the runner",
    "uppercase type": "FEAT: add runner",
    "empty scope": "feat(): add runner",
    "missing blank line": "feat: add runner\nwith a body glued to the header",
    "body line too long": "feat: add runner\n\n" + "b" * 101,
    "empty message": "",
    "only comments": "# Please enter the commit message\n",
}

# git keeps comment lines and the scissors section with -m or -F, so the hook cannot reject these;
# range mode validates the stored message and must.
HIDDEN_FROM_HOOK = {
    "trailer after scissors": (
        f"feat: add runner\n\n{SCISSORS_LINE}\n\nCo-Authored-By: Someone <someone@example.com>\n"
    ),
    "emoji in comment line": f"feat: add runner\n\n# shipped {ROCKET}\n",
}


@pytest.mark.parametrize("message", VALID_MESSAGES)
def test_valid_messages_pass(message: str) -> None:
    assert validate_message(message) == []


@pytest.mark.parametrize("message", INVALID_MESSAGES.values(), ids=INVALID_MESSAGES.keys())
def test_invalid_messages_fail(message: str) -> None:
    assert validate_message(message) != []


def test_header_of_exactly_max_length_passes() -> None:
    header = "feat: " + "a" * (check_commit_msg.MAX_HEADER_LENGTH - len("feat: "))
    assert validate_header(header) == []


def test_errors_are_ascii_and_name_code_points() -> None:
    errors = validate_message(f"feat: add launch button {ROCKET}")
    assert any("U+1F680" in error for error in errors)
    assert all(error.isascii() for error in errors)


def test_git_comments_and_scissors_are_ignored() -> None:
    message = (
        "feat: add runner\n\n# a comment git strips\n"
        "# ------------------------ >8 ------------------------\n"
        f"diff with {E_ACUTE} and a very long line {'x' * 120}\n"
    )
    assert strip_git_comments(message) == "feat: add runner"
    assert validate_hook_message(message) == []
    assert validate_message(message) != []


@pytest.mark.parametrize("message", HIDDEN_FROM_HOOK.values(), ids=HIDDEN_FROM_HOOK.keys())
def test_stored_messages_are_validated_verbatim(message: str) -> None:
    assert validate_hook_message(message) == []
    assert validate_message(message) != []


SINGLE_LINE_TEXT = st.text(
    alphabet=st.characters(exclude_categories=("Cs", "Cc", "Zl", "Zp")), min_size=1
)


@given(SINGLE_LINE_TEXT.filter(lambda text: not text.isascii()))
def test_any_non_ascii_text_is_rejected(text: str) -> None:
    assert validate_message(f"feat: add runner\n\nx{text}") != []


def test_title_mode(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--title", "feat: add runner"]) == 0
    assert main(["--title", f"feat: add runner {ROCKET}"]) == 1
    assert "U+1F680" in capsys.readouterr().err


def test_file_mode_accepts_valid_and_rejects_invalid(tmp_path: Path) -> None:
    message_file = tmp_path / "COMMIT_EDITMSG"
    message_file.write_text("feat: add runner\n", encoding="utf-8")
    assert main([str(message_file)]) == 0
    message_file.write_text("feat: Add runner.\n", encoding="utf-8")
    assert main([str(message_file)]) == 1


def test_file_mode_rejects_invalid_utf8(tmp_path: Path) -> None:
    message_file = tmp_path / "COMMIT_EDITMSG"
    message_file.write_bytes(b"feat: add runner \xff\n")
    assert main([str(message_file)]) == 1


def test_range_mode_reports_only_bad_commits(
    git_repo: Path,
    git: GitRunner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(git_repo)
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    git("tag", "base")
    git("commit", "-q", "--allow-empty", "-m", "feat: add runner")
    assert main(["--range", "base..HEAD"]) == 0
    git("commit", "-q", "--allow-empty", "-m", "Feat: Add Runner.")
    assert main(["--range", "base..HEAD"]) == 1
    assert "checked 2 commit(s)" in capsys.readouterr().out


def test_range_mode_passes_on_empty_range(
    git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(git_repo)
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    assert main(["--range", "HEAD..HEAD"]) == 0


def test_range_mode_fails_clearly_on_missing_base(
    git_repo: Path,
    git: GitRunner,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(git_repo)
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    assert main(["--range", "origin/main..HEAD"]) == 1
    assert "base ref 'origin/main' does not exist" in capsys.readouterr().err
