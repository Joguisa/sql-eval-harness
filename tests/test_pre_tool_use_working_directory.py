"""Regression tests: the hook finds the repository a command runs in, or blocks the command."""

from __future__ import annotations

from pathlib import Path

import pytest

import pre_tool_use
from conftest import GitRunner
from shell_commands import Dialect, iter_commands, native_path
from test_pre_tool_use_hook import (
    ROCKET,
    VALID_BODY,
    assert_allowed,
    assert_blocked,
    run_hook,
    write,
)

COMMIT = "git commit -m 'feat: add runner'"
NO_REPOSITORY = "no git repository found"


def bash_path(path: Path) -> str:
    """Write a path as Git Bash does on Windows; a POSIX path is already in that form."""
    posix = path.resolve().as_posix()
    drive = path.resolve().drive
    return f"/{drive[0].lower()}{posix[len(drive) :]}" if drive else posix


@pytest.fixture
def repo(git_repo: Path, git: GitRunner) -> Path:
    """A repository on a feature branch whose main holds one commit."""
    git("commit", "-q", "--allow-empty", "-m", "chore: initialize repository")
    git("switch", "-q", "-c", "feat/work")
    return git_repo


@pytest.fixture
def elsewhere(tmp_path: Path) -> Path:
    directory = tmp_path / "elsewhere"
    directory.mkdir()
    return directory


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/c/repo", "C:/repo"),
        ("/D/a b/repo", "D:/a b/repo"),
        ("/c", "C:/"),
        ("/c/", "C:/"),
        ("C:/repo", "C:/repo"),
        ("sub/c/repo", "sub/c/repo"),
        ("..", ".."),
        ("//server/share", "//server/share"),
        ("/tmp/repo", None),
        ("/cc/repo", None),
        ("/", None),
    ],
)
def test_git_bash_paths_are_translated_on_windows(path: str, expected: str | None) -> None:
    assert native_path(path, "bash", windows=True) == expected


@pytest.mark.parametrize(
    ("dialect", "windows"), [("bash", False), ("powershell", True), ("cmd", True)]
)
@pytest.mark.parametrize("path", ["/c/repo", "/tmp/repo"])
def test_paths_are_kept_where_git_bash_does_not_read_them(
    path: str, dialect: Dialect, windows: bool
) -> None:
    assert native_path(path, dialect, windows=windows) == path


@pytest.mark.parametrize(
    "command",
    ["cd '{repo}' && " + COMMIT, "git -C '{repo}' commit -m 'feat: add runner'"],
)
def test_commit_checks_reach_the_repository(
    repo: Path, git: GitRunner, elsewhere: Path, command: str
) -> None:
    command = command.format(repo=bash_path(repo))
    assert_allowed(run_hook(command, elsewhere))
    git("switch", "-q", "main")
    assert_blocked(run_hook(command, elsewhere), "not on 'main'")


def test_emoji_scan_runs_after_cd(repo: Path, elsewhere: Path) -> None:
    write(repo / "notes.md", f"Shipped {ROCKET}\n")
    result = run_hook(f"cd '{bash_path(repo)}' && {COMMIT}", elsewhere)
    assert_blocked(result, "notes.md:1:9: emoji U+1F680")


def test_nested_bash_script_uses_bash_paths(repo: Path, git: GitRunner, elsewhere: Path) -> None:
    git("switch", "-q", "main")
    command = f'bash -c \'cd "{bash_path(repo)}" && git commit -m "feat: add runner"\''
    assert_blocked(run_hook(command, elsewhere, "PowerShell"), "not on 'main'")


def test_files_are_read_through_bash_paths(repo: Path, tmp_path: Path, elsewhere: Path) -> None:
    message = write(tmp_path / "msg.txt", "feat: add runner\n")
    body = write(tmp_path / "body.md", VALID_BODY)
    commit = f"cd '{bash_path(repo)}' && git commit -F '{bash_path(message)}'"
    create = (
        f"cd '{bash_path(repo)}' && gh pr create --title 'feat: add runner' "
        f"--body-file '{bash_path(body)}'"
    )
    assert_allowed(run_hook(commit, elsewhere))
    assert_allowed(run_hook(create, elsewhere))


@pytest.mark.parametrize("target", ["missing", "elsewhere"])
@pytest.mark.parametrize(
    "command",
    [
        COMMIT,
        "gh pr create --title 'feat: add runner' --body 'x' --head feat/work",
        "git push origin feat/work",
    ],
)
def test_unresolvable_repository_is_blocked(
    tmp_path: Path, elsewhere: Path, target: str, command: str
) -> None:
    directory = bash_path(tmp_path / target)
    assert_blocked(run_hook(f"cd '{directory}' && {command}", elsewhere), NO_REPOSITORY)


@pytest.mark.parametrize(
    "command",
    [
        'cd "$TARGET" && ' + COMMIT,
        "git -C \"$TARGET\" commit -m 'feat: add runner'",
        "cd ~/repo && " + COMMIT,
        "cd \"$TARGET\" || cd '{repo}'; " + COMMIT,
        "cd \"$TARGET\" && git -C '{repo}' commit -m 'feat: add runner'",
    ],
)
def test_computed_directory_is_blocked(repo: Path, command: str) -> None:
    result = run_hook(command.format(repo=bash_path(repo)), repo)
    assert_blocked(result, "cannot be determined")


@pytest.mark.parametrize(
    "command",
    [
        "cd ~ && cd '{repo}' && " + COMMIT,
        "cd ~ && git -C '{repo}' commit -m 'feat: add runner'",
    ],
)
def test_absolute_path_replaces_an_unmapped_directory(
    repo: Path, git: GitRunner, elsewhere: Path, command: str
) -> None:
    command = command.format(repo=bash_path(repo))
    assert_allowed(run_hook(command, elsewhere))
    git("switch", "-q", "main")
    assert_blocked(run_hook(command, elsewhere), "not on 'main'")


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("cd \"$TARGET\" && git ci -m 'feat: add runner'", "cannot be determined"),
        ("cd '{missing}' && git ci -m 'feat: add runner'", NO_REPOSITORY),
    ],
)
def test_global_alias_is_expanded_when_the_directory_does_not_resolve(
    repo: Path, git: GitRunner, tmp_path: Path, command: str, reason: str
) -> None:
    git("config", "--global", "alias.ci", "commit")
    command = command.format(missing=bash_path(tmp_path / "missing"))
    assert_blocked(run_hook(command, repo), reason)


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("cd /c/no-such-repository && " + COMMIT, "no-such-repository"),
        ("git -C /c/no-such-repository commit -m 'feat: add runner'", "no-such-repository"),
        ("cd /tmp/repo && " + COMMIT, "cannot be determined"),
        ("git -C /tmp/repo commit -m 'feat: add runner'", "cannot be determined"),
        ("git commit -F /tmp/message.txt", "cannot be resolved"),
    ],
)
def test_hook_applies_the_windows_path_rules(
    repo: Path, monkeypatch: pytest.MonkeyPatch, command: str, reason: str
) -> None:
    monkeypatch.setattr(pre_tool_use, "WINDOWS", True)
    reasons = "\n".join(pre_tool_use.evaluate(command, "bash", repo))
    assert reason in reasons
    assert "/c/no-such-repository" not in reasons


@pytest.mark.parametrize(
    ("source", "dialect"),
    [("cd /c/repo", "powershell"), ("cmd /c 'cd x'", "cmd")],
)
def test_commands_remember_their_dialect(source: str, dialect: Dialect) -> None:
    outer: Dialect = "powershell"
    assert [command.dialect for command in iter_commands(source, outer)] == [dialect]
