from __future__ import annotations

from pathlib import Path

import pytest

from check_test_changes import (
    DEFAULT_PATTERNS,
    changed_tests,
    is_test_path,
    justification_errors,
    load_patterns,
    main,
    markdown_sections,
)
from conftest import GitRunner

JUSTIFIED_BODY = """## What
Rename the parser.

## Test changes
<!-- Explain why each existing test changed. -->
tests/test_parser.py: the parser was renamed, so the import changed; assertions are unchanged.
"""


@pytest.fixture
def repo_with_test(git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch) -> Path:
    (git_repo / "tests").mkdir()
    (git_repo / "tests" / "test_parser.py").write_text("def test_a():\n    pass\n")
    (git_repo / "tests" / "conftest.py").write_text("")
    (git_repo / "src.py").write_text("VALUE = 1\n")
    git("add", ".")
    git("commit", "-m", "chore: initialize repository")
    git("tag", "base")
    git("switch", "-c", "feat/change")
    monkeypatch.chdir(git_repo)
    return git_repo


def _commit_all(git: GitRunner) -> None:
    git("add", "-A")
    assert git("commit", "-m", "feat: change").returncode == 0


@pytest.mark.parametrize(
    "path",
    ["tests/test_a.py", "tests/data/fixture.json", "pkg/tests/test_b.py", "test_root.py",
     "pkg/module_test.py", "conftest.py", "variants/python/tests/test_text.py"],
)  # fmt: skip
def test_test_paths_are_recognized(path: str) -> None:
    assert is_test_path(path, DEFAULT_PATTERNS)


@pytest.mark.parametrize("path", ["src.py", "scripts/check.py", "docs/testing.md", "contest.py"])
def test_other_paths_are_not_tests(path: str) -> None:
    assert not is_test_path(path, DEFAULT_PATTERNS)


def test_modified_test_is_detected(repo_with_test: Path, git: GitRunner) -> None:
    (repo_with_test / "tests" / "test_parser.py").write_text("def test_a():\n    assert True\n")
    _commit_all(git)
    assert changed_tests("base..HEAD", DEFAULT_PATTERNS) == [("M", "tests/test_parser.py")]


def test_deleted_test_is_detected(repo_with_test: Path, git: GitRunner) -> None:
    (repo_with_test / "tests" / "test_parser.py").unlink()
    _commit_all(git)
    assert changed_tests("base..HEAD", DEFAULT_PATTERNS) == [("D", "tests/test_parser.py")]


def test_renamed_and_edited_test_is_detected(repo_with_test: Path, git: GitRunner) -> None:
    git("mv", "tests/test_parser.py", "tests/test_reader.py")
    (repo_with_test / "tests" / "test_reader.py").write_text("def test_a():\n    pass\n\n\n")
    _commit_all(git)
    assert ("D", "tests/test_parser.py") in changed_tests("base..HEAD", DEFAULT_PATTERNS)


def test_modified_fixture_is_detected(repo_with_test: Path, git: GitRunner) -> None:
    (repo_with_test / "tests" / "conftest.py").write_text("X = 1\n")
    _commit_all(git)
    assert changed_tests("base..HEAD", DEFAULT_PATTERNS) == [("M", "tests/conftest.py")]


def test_new_test_and_source_changes_are_allowed(repo_with_test: Path, git: GitRunner) -> None:
    (repo_with_test / "tests" / "test_new.py").write_text("def test_b():\n    pass\n")
    (repo_with_test / "src.py").write_text("VALUE = 2\n")
    _commit_all(git)
    assert changed_tests("base..HEAD", DEFAULT_PATTERNS) == []


def test_changes_on_the_base_branch_are_ignored(repo_with_test: Path, git: GitRunner) -> None:
    git("switch", "main")
    (repo_with_test / "tests" / "test_parser.py").write_text("def test_a():\n    assert 1\n")
    _commit_all(git)
    git("tag", "-f", "base")
    git("switch", "feat/change")
    assert changed_tests("base..HEAD", DEFAULT_PATTERNS) == []


def test_missing_base_is_reported(repo_with_test: Path) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        changed_tests("origin/main..HEAD", DEFAULT_PATTERNS)


def test_markdown_sections_strip_comments() -> None:
    sections = markdown_sections("## What\nx\n<!-- hint -->\n### Test changes\n<!--\nhint\n-->\n")
    assert sections == {"what": "x", "test changes": ""}


def test_justified_body_passes() -> None:
    assert justification_errors(JUSTIFIED_BODY) == []


@pytest.mark.parametrize(
    "body",
    [
        None,
        "## What\nRename.\n",
        "## Test changes\n<!-- Explain why. -->\n",
        "## Test changes\nNone.\n",
        "## Test changes\nN/A\n## Risk\nLow\n",
        "## Test changes\n-\n",
    ],
    ids=["no body", "no section", "only comment", "none", "n/a", "dash"],
)
def test_unjustified_body_fails(body: str | None) -> None:
    assert justification_errors(body)


def test_cli_fails_without_justification(
    repo_with_test: Path, git: GitRunner, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo_with_test / "tests" / "test_parser.py").unlink()
    _commit_all(git)
    assert main(["--range", "base..HEAD"]) == 1
    err = capsys.readouterr().err
    assert "D tests/test_parser.py" in err
    assert "pass --body-file" in err


def test_cli_passes_with_justification(
    repo_with_test: Path, git: GitRunner, tmp_path: Path
) -> None:
    (repo_with_test / "tests" / "test_parser.py").write_text("def test_a():\n    assert True\n")
    _commit_all(git)
    body = tmp_path / "body.md"
    body.write_bytes(b"\xef\xbb\xbf" + JUSTIFIED_BODY.encode())
    assert main(["--range", "base..HEAD", "--body-file", str(body)]) == 0


def test_cli_reads_utf16_body(repo_with_test: Path, git: GitRunner, tmp_path: Path) -> None:
    (repo_with_test / "tests" / "test_parser.py").unlink()
    _commit_all(git)
    body = tmp_path / "body.md"
    body.write_text(JUSTIFIED_BODY, encoding="utf-16")
    assert main(["--range", "base..HEAD", "--body-file", str(body)]) == 0


def test_cli_passes_without_test_changes(repo_with_test: Path) -> None:
    assert main(["--range", "base..HEAD"]) == 0


def test_patterns_come_from_config(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text('[tool.check-test-changes]\npatterns = ["spec/*"]\n')
    assert load_patterns(config) == ["spec/*"]
    config.write_text('[tool.check-test-changes]\npatterns = "spec/*"\n')
    with pytest.raises(ValueError, match="list of strings"):
        load_patterns(config)


def test_default_patterns_without_config(tmp_path: Path) -> None:
    assert load_patterns(tmp_path / "missing.toml") == list(DEFAULT_PATTERNS)
