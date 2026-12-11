from __future__ import annotations

from pathlib import Path

import pytest

from check_branch_name import main, validate_branch_name
from conftest import GitRunner

VALID = (
    "feat/runner-resume",
    "fix/x",
    "docs/readme-status",
    "ci/github-actions",
    "chore/t1-agent-guardrails",
    "perf/cache-2",
    "feat/" + "a" * 50,
)

INVALID = {
    "default branch": "main",
    "no type": "runner-resume",
    "unknown type": "feature/runner-resume",
    "uppercase": "feat/Runner-resume",
    "underscore": "feat/runner_resume",
    "double hyphen": "feat/runner--resume",
    "trailing hyphen": "feat/runner-",
    "leading hyphen": "feat/-runner",
    "nested slash": "feat/runner/resume",
    "empty description": "feat/",
    "too long": "feat/" + "a" * 51,
    "non ascii": "feat/accent-" + chr(0x00E9),
    "spaces": "feat/runner resume",
}


@pytest.mark.parametrize("name", VALID)
def test_valid_names_pass(name: str) -> None:
    assert validate_branch_name(name) == []


@pytest.mark.parametrize("name", INVALID.values(), ids=INVALID.keys())
def test_invalid_names_fail(name: str) -> None:
    assert validate_branch_name(name)


def test_cli_reports_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["feature/x"]) == 1
    assert "unknown type 'feature'" in capsys.readouterr().err


def test_cli_accepts_valid_name() -> None:
    assert main(["feat/x"]) == 0


def test_current_branch_mode_skips_main(
    git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("commit", "--allow-empty", "-m", "chore: initialize repository")
    monkeypatch.chdir(git_repo)
    assert main([]) == 0


def test_current_branch_mode_skips_detached_head(
    git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("commit", "--allow-empty", "-m", "chore: initialize repository")
    git("checkout", "--detach")
    monkeypatch.chdir(git_repo)
    assert main([]) == 0


def test_current_branch_mode_checks_feature_branch(
    git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("commit", "--allow-empty", "-m", "chore: initialize repository")
    git("switch", "-c", "wip")
    monkeypatch.chdir(git_repo)
    assert main([]) == 1
    git("switch", "-c", "feat/wip")
    assert main([]) == 0
