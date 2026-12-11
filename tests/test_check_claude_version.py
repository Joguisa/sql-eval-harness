from __future__ import annotations

import sys
from pathlib import Path

import pytest

from check_claude_version import MINIMUM_VERSION, main, parse_version, version_errors

MINIMUM = ".".join(map(str, MINIMUM_VERSION))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2.1.341 (Claude Code)\n", (2, 1, 341)),
        ("2.1.295", (2, 1, 295)),
        ("  10.0.1 (Claude Code)", (10, 0, 1)),
        ("Claude Code 2.1.341", None),
        ("", None),
    ],
)
def test_parse_version(text: str, expected: tuple[int, int, int] | None) -> None:
    assert parse_version(text) == expected


@pytest.mark.parametrize("text", [f"{MINIMUM} (Claude Code)", "2.1.341 (Claude Code)", "3.0.0"])
def test_supported_versions_pass(text: str) -> None:
    assert version_errors(text) == []


@pytest.mark.parametrize("text", ["2.1.294 (Claude Code)", "2.0.999", "1.9.9"])
def test_older_versions_fail(text: str) -> None:
    (error,) = version_errors(text)
    assert "older than" in error
    assert "onFailure" in error


def test_unreadable_version_fails() -> None:
    (error,) = version_errors("unknown")
    assert "cannot read the version" in error


def test_missing_executable_is_skipped_unless_required(capsys: pytest.CaptureFixture[str]) -> None:
    missing = "claude-executable-that-does-not-exist"
    assert main(["--executable", missing]) == 0
    assert "skipped" in capsys.readouterr().out
    assert main(["--executable", missing, "--require"]) == 1
    assert "not found" in capsys.readouterr().err


def _fake_claude(directory: Path, version: str) -> Path:
    if sys.platform == "win32":
        fake = directory / "claude.cmd"
        fake.write_text(f"@echo {version} (Claude Code)\r\n", encoding="ascii")
    else:
        fake = directory / "claude"
        fake.write_text(f"#!/bin/sh\necho '{version} (Claude Code)'\n", encoding="ascii")
        fake.chmod(0o755)
    return fake


@pytest.mark.parametrize(("version", "status"), [("2.1.200", 1), (MINIMUM, 0)])
def test_installed_version_is_checked(tmp_path: Path, version: str, status: int) -> None:
    fake = _fake_claude(tmp_path, version)
    assert main(["--executable", str(fake), "--require"]) == status
