from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from dotnet_coverage import REPORT_NAME, find_reports, main


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def _report(results: Path, run: str) -> Path:
    path = results / run / REPORT_NAME
    path.parent.mkdir(parents=True)
    path.write_text("<coverage />", encoding="utf-8")
    return path


def test_reports_are_found_in_every_run_directory(tmp_path: Path) -> None:
    second = _report(tmp_path, "b")
    first = _report(tmp_path, "a")
    (tmp_path / "a" / "other.xml").write_text("", encoding="utf-8")
    assert find_reports(tmp_path) == [first, second]


def test_test_clears_stale_reports_and_collects_coverage(
    tmp_path: Path, commands: list[list[str]]
) -> None:
    results = tmp_path / "TestResults"
    _report(results, "stale")
    assert main(["--results", str(results), "test", "--", "--no-build", "-c", "Release"]) == 0
    assert not results.exists()
    assert commands == [
        [
            "dotnet",
            "test",
            "--no-build",
            "-c",
            "Release",
            "--collect",
            "XPlat Code Coverage",
            "--results-directory",
            str(results),
        ]
    ]


def test_test_returns_the_dotnet_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda command, **_: subprocess.CompletedProcess(command, 3)
    )
    assert main(["--results", str(tmp_path / "r"), "test"]) == 3


def test_diff_passes_every_report_to_diff_cover(tmp_path: Path, commands: list[list[str]]) -> None:
    reports = [_report(tmp_path, "a"), _report(tmp_path, "b")]
    assert main(["--results", str(tmp_path), "diff", "--compare-branch", "origin/dev"]) == 0
    assert commands == [["diff-cover", *map(str, reports), "--compare-branch=origin/dev"]]


def test_diff_without_reports_fails(
    tmp_path: Path, commands: list[list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--results", str(tmp_path), "diff"]) == 1
    assert commands == []
    assert "run the tests with coverage first" in capsys.readouterr().err
