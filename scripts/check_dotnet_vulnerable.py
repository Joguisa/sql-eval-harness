"""Fail when a .NET project references a NuGet package with a known vulnerability.

`dotnet list package --vulnerable` reports findings but exits with code 0, so this script runs it
with `--format json` and turns any finding at or above the chosen severity into a failure.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SEVERITIES = ("low", "moderate", "high", "critical")
PACKAGE_GROUPS = ("topLevelPackages", "transitivePackages")


@dataclass(frozen=True)
class Finding:
    """One vulnerable package resolved by one project and target framework."""

    project: str
    framework: str
    package: str
    version: str
    severity: str
    advisory: str

    def __str__(self) -> str:
        return (
            f"{self.project} [{self.framework}]: {self.package} {self.version} has a "
            f"{self.severity} severity vulnerability, {self.advisory}"
        )


def _severity_rank(severity: str) -> int:
    normalized = severity.strip().lower()
    # An unknown label is treated as the most severe, so a format change cannot hide a finding.
    return SEVERITIES.index(normalized) if normalized in SEVERITIES else len(SEVERITIES)


def parse_report(
    report: dict[str, Any], min_severity: str = "low"
) -> tuple[list[Finding], list[str]]:
    """Return the findings at or above min_severity and the problems the report declares."""
    threshold = _severity_rank(min_severity)
    # Any declared problem fails the check, warnings included: a report that could not consult
    # the vulnerability data must not read as a clean one.
    problems = [
        f"{problem.get('level', 'error')}: {problem.get('text', problem)}"
        for problem in report.get("problems", [])
    ]
    findings: list[Finding] = []
    for project in report.get("projects", []):
        for framework in project.get("frameworks", []):
            for group in PACKAGE_GROUPS:
                for package in framework.get(group, []):
                    for vulnerability in package.get("vulnerabilities", []):
                        severity = str(vulnerability.get("severity", "unknown"))
                        if _severity_rank(severity) < threshold:
                            continue
                        findings.append(
                            Finding(
                                project=str(project.get("path", "?")),
                                framework=str(framework.get("framework", "?")),
                                package=str(package.get("id", "?")),
                                version=str(package.get("resolvedVersion", "?")),
                                severity=severity,
                                advisory=str(vulnerability.get("advisoryurl", "")),
                            )
                        )
    return findings, problems


def run_dotnet_list(target: str | None) -> tuple[int, str]:
    """Run the vulnerable package listing and return its exit code and JSON output."""
    command = ["dotnet", "list"]
    if target:
        command.append(target)
    command += ["package", "--vulnerable", "--include-transitive", "--format", "json"]
    result = subprocess.run(command, capture_output=True, check=False)
    return result.returncode, result.stdout.decode("utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    """List vulnerable packages of a solution or project and fail on any finding."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", help="solution or project; defaults to the cwd")
    parser.add_argument("--min-severity", choices=SEVERITIES, default="low")
    parser.add_argument(
        "--report", type=Path, help="read a saved JSON report instead of running dotnet"
    )
    args = parser.parse_args(argv)

    if args.report is not None:
        returncode, output = 0, args.report.read_text(encoding="utf-8")
    else:
        returncode, output = run_dotnet_list(args.target)
    try:
        report: Any = json.loads(output)
    except ValueError:
        print(
            f"vulnerable packages: dotnet did not return a JSON report:\n{output}", file=sys.stderr
        )
        return 1
    if not isinstance(report, dict):
        print("vulnerable packages: the JSON report is not an object", file=sys.stderr)
        return 1

    findings, problems = parse_report(report, args.min_severity)
    for problem in problems:
        print(f"vulnerable packages: {problem}", file=sys.stderr)
    for finding in findings:
        print(f"vulnerable packages: {finding}", file=sys.stderr)
    if returncode != 0 and not problems:
        print(f"vulnerable packages: dotnet exited with code {returncode}", file=sys.stderr)
    if findings or problems or returncode != 0:
        return 1
    print(f"no vulnerable packages at {args.min_severity} severity or above")
    return 0


if __name__ == "__main__":
    sys.exit(main())
