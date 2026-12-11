from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

import check_dotnet_vulnerable
from check_dotnet_vulnerable import main, parse_report

PROJECT = "C:/repo/src/App/App.csproj"


def _report(*packages: dict[str, Any], group: str = "topLevelPackages") -> dict[str, Any]:
    # Shape captured from `dotnet list package --vulnerable --format json` (SDK 10.0.401).
    return {
        "version": 1,
        "parameters": "--vulnerable --include-transitive",
        "projects": [
            {"path": PROJECT, "frameworks": [{"framework": "net10.0", group: list(packages)}]}
        ],
    }


def _package(severity: str, package_id: str = "System.Net.Http") -> dict[str, Any]:
    return {
        "id": package_id,
        "requestedVersion": "4.3.0",
        "resolvedVersion": "4.3.0",
        "vulnerabilities": [
            {
                "severity": severity,
                "advisoryurl": "https://github.com/advisories/GHSA-7jgj-8wvc-jh57",
            }
        ],
    }


CLEAN_REPORT: dict[str, Any] = {
    "version": 1,
    "projects": [{"path": PROJECT}, {"path": "C:/repo/tests/App.Tests/App.Tests.csproj"}],
}


def test_clean_report_has_no_findings() -> None:
    assert parse_report(CLEAN_REPORT) == ([], [])


@pytest.mark.parametrize("group", ["topLevelPackages", "transitivePackages"])
def test_direct_and_transitive_vulnerabilities_are_found(group: str) -> None:
    findings, problems = parse_report(_report(_package("High"), group=group))
    assert problems == []
    (finding,) = findings
    assert finding.package == "System.Net.Http"
    assert finding.version == "4.3.0"
    assert finding.framework == "net10.0"
    assert "High severity" in str(finding)


def test_findings_below_the_threshold_are_ignored() -> None:
    report = _report(_package("Low", "A"), _package("Moderate", "B"), _package("Critical", "C"))
    findings, _ = parse_report(report, "high")
    assert [finding.package for finding in findings] == ["C"]


def test_unknown_severity_counts_as_the_most_severe() -> None:
    findings, _ = parse_report(_report(_package("Severe")), "critical")
    assert len(findings) == 1


def test_every_problem_is_reported_whatever_its_level() -> None:
    report = {
        "version": 1,
        "problems": [
            {"text": "Restore failed.", "level": "error"},
            {"text": "Audit source skipped.", "level": "warning"},
        ],
    }
    assert parse_report(report) == (
        [],
        ["error: Restore failed.", "warning: Audit source skipped."],
    )


def _write(tmp_path: Path, report: object) -> Path:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def test_main_passes_on_a_clean_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--report", str(_write(tmp_path, CLEAN_REPORT))]) == 0
    assert "no vulnerable packages" in capsys.readouterr().out


def test_main_fails_on_a_finding(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--report", str(_write(tmp_path, _report(_package("High"))))]) == 1
    assert "System.Net.Http 4.3.0" in capsys.readouterr().err


def test_main_applies_the_minimum_severity(tmp_path: Path) -> None:
    report = _write(tmp_path, _report(_package("Moderate")))
    assert main(["--report", str(report), "--min-severity", "high"]) == 0


def test_main_fails_on_a_restore_problem(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Shape captured when restore failed on NU1903 before the listing could run.
    report = {"version": 1, "problems": [{"text": "Restore failed.", "level": "error"}]}
    assert main(["--report", str(_write(tmp_path, report))]) == 1
    assert "Restore failed." in capsys.readouterr().err


@pytest.mark.parametrize("content", ["not json", "[]"])
def test_main_fails_closed_on_unreadable_output(tmp_path: Path, content: str) -> None:
    path = tmp_path / "report.json"
    path.write_text(content, encoding="utf-8")
    assert main(["--report", str(path)]) == 1


def test_main_fails_when_dotnet_fails_without_a_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        check_dotnet_vulnerable, "run_dotnet_list", lambda target: (1, json.dumps(CLEAN_REPORT))
    )
    assert main([]) == 1


def test_dotnet_is_called_with_json_output_and_transitive_packages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps(CLEAN_REPORT).encode(), b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert main(["App.slnx"]) == 0
    assert calls == [
        [
            "dotnet",
            "list",
            "App.slnx",
            "package",
            "--vulnerable",
            "--include-transitive",
            "--format",
            "json",
        ]
    ]
