"""Run the Claude Code PreToolUse hook as Claude Code does: JSON on stdin, exit code 2 blocks."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GitRunner

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "pre_tool_use.py"
ROCKET = chr(0x1F680)
E_ACUTE = chr(0x00E9)
BLOCKED = 2

VALID_BODY = """## What
Add the runner.

## Why
Runs need to resume.

## How it was tested
uv run just check

## Test changes
None.

## Risk
Low.

## Squash message
Add a resumable runner.
"""


def run_hook(
    command: str, cwd: Path, tool: str = "Bash", *, ascii_json: bool = True
) -> subprocess.CompletedProcess[str]:
    payload = {
        "session_id": "test",
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": {"command": command, "description": "test"},
        "cwd": str(cwd),
    }
    raw = json.dumps(payload, ensure_ascii=ascii_json).encode("utf-8")
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=raw, capture_output=True, check=False
    )
    return subprocess.CompletedProcess(
        result.args, result.returncode, result.stdout.decode(), result.stderr.decode("utf-8")
    )


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the starting repository once; each test gets a copy, which is much faster."""
    base = tmp_path_factory.mktemp("template")
    empty_config = base / "empty.gitconfig"
    empty_config.write_text("", encoding="utf-8")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(empty_config), "GIT_CONFIG_NOSYSTEM": "1"}
    work, remote = base / "repo", base / "remote.git"
    (work / "tests").mkdir(parents=True)
    (work / "tests" / "test_existing.py").write_text("def test_a():\n    pass\n")
    for args, cwd in (
        (["init", "-q", "--bare", "-b", "main", str(remote)], base),
        (["init", "-q", "-b", "main"], work),
        (["config", "user.name", "Test User"], work),
        (["config", "user.email", "test@example.com"], work),
        (["config", "commit.gpgsign", "false"], work),
        (["config", "core.autocrlf", "false"], work),
        (["add", "."], work),
        (["commit", "-q", "-m", "chore: initialize repository"], work),
        (["remote", "add", "origin", str(remote)], work),
        (["push", "-q", "origin", "main"], work),
        (["fetch", "-q", "origin"], work),
        (["switch", "-q", "-c", "feat/work"], work),
    ):
        subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)
    return base


@pytest.fixture
def repo(git_repo: Path, git: GitRunner, tmp_path: Path, template: Path) -> Path:
    """A repository on a feature branch with an origin whose main holds one test file."""
    shutil.rmtree(git_repo)
    shutil.copytree(template / "repo", git_repo)
    shutil.copytree(template / "remote.git", tmp_path / "remote.git")
    git("remote", "set-url", "origin", str(tmp_path / "remote.git"))
    return git_repo


def assert_blocked(result: subprocess.CompletedProcess[str], reason: str) -> None:
    assert result.returncode == BLOCKED, result.stderr
    assert reason in result.stderr
    assert "Blocked by the repository guardrails" in result.stderr


def assert_allowed(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_text(text, encoding=encoding, newline="\n")
    return path


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_valid_commit_is_allowed(repo: Path, tool: str) -> None:
    assert_allowed(run_hook("git commit -m 'feat: add runner'", repo, tool))


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("ascii_json", [True, False])
def test_commit_with_emoji_is_blocked(repo: Path, tool: str, ascii_json: bool) -> None:
    result = run_hook(
        f"git commit -m 'feat: add runner {ROCKET}'", repo, tool, ascii_json=ascii_json
    )
    assert_blocked(result, "non-ASCII characters are not allowed: U+1F680")


def test_powershell_unicode_escape_emoji_is_blocked(repo: Path) -> None:
    result = run_hook('git commit -m "feat: add runner `u{1F680}"', repo, "PowerShell")
    assert_blocked(result, "U+1F680")


def test_commit_with_non_ascii_message_is_blocked(repo: Path) -> None:
    result = run_hook(f'git commit -m "feat: add r{E_ACUTE}sum{E_ACUTE} runner"', repo)
    assert_blocked(result, "U+00E9")


def test_co_authored_by_in_heredoc_is_blocked(repo: Path) -> None:
    command = (
        "git commit -m \"$(cat <<'EOF'\nfeat: add runner\n\n"
        'Co-Authored-By: Claude <noreply@anthropic.com>\nEOF\n)"'
    )
    assert_blocked(run_hook(command, repo), "attribution trailers and tool credits are not allowed")


def test_co_authored_by_in_powershell_here_string_is_blocked(repo: Path) -> None:
    command = (
        "git commit -m @'\nfeat: add runner\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n'@"
    )
    assert_blocked(run_hook(command, repo, "PowerShell"), "attribution trailers")


def test_co_authored_by_trailer_option_is_blocked(repo: Path) -> None:
    command = "git commit -m 'feat: add runner' --trailer 'Co-authored-by: A <a@example.com>'"
    assert_blocked(run_hook(command, repo), "attribution trailers")


def test_generated_with_in_message_file_is_blocked(repo: Path, tmp_path: Path) -> None:
    message = write(tmp_path / "msg.txt", "feat: add runner\n\nGenerated with a tool\n")
    assert_blocked(run_hook(f"git commit -F '{message}'", repo), "attribution trailers")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_message_file_encodings_are_read(repo: Path, tmp_path: Path, encoding: str) -> None:
    message = write(tmp_path / "msg.txt", f"feat: add runner\n\nBody with {E_ACUTE}.\n", encoding)
    assert_blocked(run_hook(f"git commit -F '{message}'", repo, "PowerShell"), "U+00E9")


def test_valid_message_file_is_allowed(repo: Path, tmp_path: Path) -> None:
    message = write(tmp_path / "msg.txt", "feat: add runner\n\nExplain why.\n")
    assert_allowed(run_hook(f"git commit -F '{message}'", repo))


def test_stdin_heredoc_message_is_checked(repo: Path) -> None:
    command = "git commit -F - <<'EOF'\nfeat: add runner\n\nCo-Authored-By: A <a@b>\nEOF\n"
    assert_blocked(run_hook(command, repo), "attribution trailers")


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("git commit --no-verify -m 'feat: add runner'", "--no-verify"),
        ("git commit -anm 'feat: add runner'", "--no-verify"),
        ("git commit --no-veri -m 'feat: add runner'", "--no-verify"),
        ("git -c core.hooksPath=/dev/null commit -m 'feat: add runner'", "core.hooksPath"),
        ("git -c alias.ci=commit ci -m 'feat: add runner'", "alias"),
        ("GIT_CONFIG_COUNT=1 git commit -m 'feat: add runner'", "GIT_CONFIG"),
        ("git commit", "no message given"),
        ("git commit -m \"$MESSAGE\"", "shell expansion"),
        ("git commit -F missing.txt", "does not exist yet"),
        ("git commit -C HEAD", "reuses a message"),
        ("git commit --fixup HEAD", "--fixup"),
        ("git commit -e -m 'feat: add runner'", "--edit"),
        ("git commit -m 'feat: Added runner.'", "description must"),
        ('bash -c "git commit --no-verify -m x"', "--no-verify"),
        ('git commit -m "feat: unterminated', "cannot inspect"),
    ],
)  # fmt: skip
def test_bad_commits_are_blocked(repo: Path, command: str, reason: str) -> None:
    assert_blocked(run_hook(command, repo), reason)


def test_commit_on_main_is_blocked(repo: Path, git: GitRunner) -> None:
    git("switch", "-q", "main")
    assert_blocked(run_hook("git commit -m 'feat: add runner'", repo), "not on 'main'")


def test_commit_on_badly_named_branch_is_blocked(repo: Path, git: GitRunner) -> None:
    git("switch", "-q", "-c", "wip")
    assert_blocked(run_hook("git commit -m 'feat: add runner'", repo), "type/short-kebab")


def test_switch_in_the_same_call_is_tracked(repo: Path) -> None:
    command = "git switch main && git commit -m 'feat: add runner'"
    assert_blocked(run_hook(command, repo, "PowerShell"), "not on 'main'")


def test_emoji_in_repository_file_is_blocked(repo: Path) -> None:
    write(repo / "notes.md", f"Shipped {ROCKET}\n")
    assert_blocked(run_hook("git commit -m 'docs: add notes'", repo), "notes.md:1:9: emoji U+1F680")


def test_ignored_files_are_not_scanned(repo: Path) -> None:
    write(repo / ".gitignore", "scratch/\n")
    (repo / "scratch").mkdir()
    write(repo / "scratch" / "notes.md", f"{ROCKET}\n")
    assert_allowed(run_hook("git commit -m 'chore: ignore scratch'", repo))


def test_amend_without_edit_checks_the_stored_message(repo: Path, git: GitRunner) -> None:
    git("commit", "--allow-empty", "-m", "feat: add runner", "-m", "Co-Authored-By: A <a@b>")
    assert_blocked(run_hook("git commit --amend --no-edit", repo), "attribution trailers")


def test_commit_in_other_directory_uses_that_repository(repo: Path, tmp_path: Path) -> None:
    command = f"cd '{tmp_path}' && git -C repo commit -m 'feat: add runner'"
    assert_allowed(run_hook(command, tmp_path / "elsewhere"))


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("git push origin main", "targets main"),
        ("git push origin HEAD:main", "targets main"),
        ("git push origin feat/work:refs/heads/main", "targets main"),
        ("git -C . push origin main", "targets main"),
        ("git push -f origin feat/work", "force push"),
        ("git push --force-with-lease origin feat/work", "force push"),
        ("git push origin +feat/work", "reserved for the owner"),
        ("git push --tags origin", "tags"),
        ("git push origin refs/tags/v1", "tag"),
        ("git push --delete origin feat/old", "deleting remote branches"),
        ("git push origin :feat/old", "deletes a remote branch"),
        ("git push --all origin", "would include main"),
        ("git push --mirror origin", "mirror"),
        ("git push --no-verify origin feat/work", "--no-verify"),
        ("bash -c 'git push origin main'", "targets main"),
        ("powershell -Command \"git push origin main\"", "targets main"),
        ("git push origin $BRANCH", "computed by the shell"),
        ("result=$(git push origin main)", "targets main"),
    ],
)  # fmt: skip
def test_protected_pushes_are_blocked(repo: Path, command: str, reason: str) -> None:
    assert_blocked(run_hook(command, repo), reason)


@pytest.mark.parametrize("command", ["git push", "git push origin", "git push origin HEAD"])
def test_push_from_main_is_blocked(repo: Path, git: GitRunner, command: str) -> None:
    git("switch", "-q", "main")
    assert_blocked(run_hook(command, repo, "PowerShell"), "main")


def test_bare_push_of_branch_tracking_main_is_blocked(repo: Path, git: GitRunner) -> None:
    git("branch", "-u", "origin/main")
    assert_blocked(run_hook("git push", repo), "tracks origin/main")


def test_push_of_existing_tag_name_is_blocked(repo: Path, git: GitRunner) -> None:
    git("tag", "v1")
    assert_blocked(run_hook("git push origin v1", repo), "pushes a tag")


@pytest.mark.parametrize(
    "command",
    ["git push -u origin feat/work", "git push origin HEAD", "git push --dry-run origin feat/work"],
)
def test_feature_branch_pushes_are_allowed(repo: Path, command: str) -> None:
    assert_allowed(run_hook(command, repo))


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("git tag v1", "tags is reserved"),
        ("gh release create v1", "releases are reserved"),
        ("gh pr merge 1 --squash", "merging pull requests"),
        ("gh pr edit 1 --body x", "editing a pull request"),
        ("gh repo edit --visibility public", "repository settings"),
        ("gh api -X POST repos/o/r/git/refs -f ref=refs/tags/v1", "write requests"),
        ("gh api repos/o/r/releases -f tag_name=v1", "write requests"),
    ],
)  # fmt: skip
def test_owner_only_operations_are_blocked(repo: Path, command: str, reason: str) -> None:
    assert_blocked(run_hook(command, repo), reason)


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        "git tag --list",
        "git log --grep 'git commit'",
        "echo 'git push origin main'",
        "gh pr view 1",
        "gh api repos/o/r/pulls/1/comments",
        "ls -la",
        "uv run just check",
        "sha=$(git rev-parse HEAD) && echo $sha",
        'out=$("/c/Program Files/Git/bin/bash.exe" -c "uv run python x.py < $FILE")',
    ],
)
def test_unrelated_commands_are_allowed(repo: Path, command: str) -> None:
    assert_allowed(run_hook(command, repo))


def test_other_tools_are_ignored(repo: Path) -> None:
    payload = json.dumps({"tool_name": "Read", "tool_input": {"file_path": "x"}, "cwd": str(repo)})
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=payload.encode(), capture_output=True, check=False
    )
    assert result.returncode == 0


@pytest.mark.parametrize("raw", [b"not json", b"{}", b'{"tool_name": "Bash", "tool_input": {}}'])
def test_malformed_input_is_blocked(raw: bytes) -> None:
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=raw, capture_output=True, check=False
    )
    assert result.returncode == BLOCKED


def _pr_create(body: Path, title: str = "feat: add runner") -> str:
    return f"gh pr create --title '{title}' --body-file '{body}' --base main"


def test_valid_pull_request_is_allowed(repo: Path, tmp_path: Path) -> None:
    body = write(tmp_path / "body.md", VALID_BODY)
    assert_allowed(run_hook(_pr_create(body), repo))


@pytest.mark.parametrize(
    ("title", "body_text", "reason"),
    [
        ("Add runner", VALID_BODY, "title: header must follow"),
        (f"feat: add runner {ROCKET}", VALID_BODY, "title: non-ASCII"),
        ("feat: add runner", VALID_BODY.replace("## Why", "## Reason"), "missing section '## Why'"),
        ("feat: add runner", VALID_BODY + f"\nShipped {ROCKET}\n", "emoji U+1F680"),
        ("feat: add runner", VALID_BODY + "\nGenerated with Claude Code\n", "attribution"),
    ],
)  # fmt: skip
def test_bad_pull_requests_are_blocked(
    repo: Path, tmp_path: Path, title: str, body_text: str, reason: str
) -> None:
    body = write(tmp_path / "body.md", body_text)
    assert_blocked(run_hook(_pr_create(body, title), repo, "PowerShell"), reason)


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("gh pr create --fill", "--fill"),
        ("gh pr create --web", "--web"),
        ("gh pr create -t 'feat: add runner' --template t.md", "--template"),
        ("gh pr create -t 'feat: add runner'", "--body-file"),
        ("gh pr create -t 'feat: add runner' -b \"$BODY\"", "shell expansion"),
    ],
)  # fmt: skip
def test_uninspectable_pull_requests_are_blocked(repo: Path, command: str, reason: str) -> None:
    assert_blocked(run_hook(command, repo), reason)


def test_pull_request_from_badly_named_branch_is_blocked(
    repo: Path, git: GitRunner, tmp_path: Path
) -> None:
    git("switch", "-q", "-c", "wip")
    body = write(tmp_path / "body.md", VALID_BODY)
    assert_blocked(run_hook(_pr_create(body), repo), "head branch")


def test_unjustified_test_change_blocks_pull_request(
    repo: Path, git: GitRunner, tmp_path: Path
) -> None:
    (repo / "tests" / "test_existing.py").unlink()
    git("commit", "-q", "-am", "test: drop flaky test")
    body = write(tmp_path / "body.md", VALID_BODY)
    assert_blocked(
        run_hook(_pr_create(body), repo), "existing tests changed (D tests/test_existing.py)"
    )


def test_justified_test_change_allows_pull_request(
    repo: Path, git: GitRunner, tmp_path: Path
) -> None:
    (repo / "tests" / "test_existing.py").unlink()
    git("commit", "-q", "-am", "test: drop duplicate test")
    justified = VALID_BODY.replace("None.", "tests/test_existing.py duplicated test_runner.py.")
    body = write(tmp_path / "body.md", justified)
    assert_allowed(run_hook(_pr_create(body), repo))
