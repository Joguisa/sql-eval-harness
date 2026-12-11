"""Exclusions in the protected test patterns: lock files and the '!' syntax (ADR 0011)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from check_test_changes import DEFAULT_PATTERNS, changed_tests, is_test_path, load_patterns
from conftest import GitRunner

ROOT = Path(__file__).resolve().parent.parent
PROJECT_FILE = "variants/dotnet/tests/App.Tests/App.Tests.csproj"
LOCK_FILE = "variants/dotnet/tests/App.Tests/packages.lock.json"


@pytest.mark.parametrize(
    "path",
    [LOCK_FILE, "tests/App.Tests/packages.lock.json", "tests/packages.lock.json"],
)
def test_lock_files_are_not_protected(path: str) -> None:
    assert not is_test_path(path, DEFAULT_PATTERNS)
    assert not is_test_path(path, load_patterns(ROOT / "pyproject.toml"))


@pytest.mark.parametrize(
    "path",
    [PROJECT_FILE, "tests/App.Tests/App.Tests.csproj", "tests/App.Tests/SlugTests.cs"],
)
def test_test_project_files_stay_protected(path: str) -> None:
    assert is_test_path(path, DEFAULT_PATTERNS)
    assert is_test_path(path, load_patterns(ROOT / "pyproject.toml"))


def test_an_exclusion_wins_whatever_its_position() -> None:
    assert not is_test_path("tests/data.json", ["!tests/data.json", "tests/*"])
    assert not is_test_path("tests/data.json", ["tests/*", "!tests/data.json"])
    assert is_test_path("tests/other.json", ["tests/*", "!tests/data.json"])


def test_exclusions_alone_protect_nothing() -> None:
    assert not is_test_path("tests/test_a.py", ["!tests/data.json"])


def test_repository_config_keeps_the_default_patterns() -> None:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        configured = tomllib.load(handle)["tool"]["check-test-changes"]["patterns"]
    assert configured == list(DEFAULT_PATTERNS)


def test_a_changed_lock_file_needs_no_justification(
    git_repo: Path, git: GitRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(git_repo)
    project = git_repo / "tests" / "App.Tests"
    project.mkdir(parents=True)
    (project / "App.Tests.csproj").write_text("<Project />\n")
    (project / "packages.lock.json").write_text('{"version": 1}\n')
    git("add", ".")
    git("commit", "-q", "-m", "test: add project")
    git("branch", "base")
    (project / "packages.lock.json").write_text('{"version": 2}\n')
    git("commit", "-q", "-am", "build: bump packages")

    assert changed_tests("base..HEAD", DEFAULT_PATTERNS) == []

    (project / "App.Tests.csproj").write_text("<Project Sdk='x' />\n")
    git("commit", "-q", "-am", "test: change project")
    assert changed_tests("base..HEAD", DEFAULT_PATTERNS) == [
        ("M", "tests/App.Tests/App.Tests.csproj")
    ]
