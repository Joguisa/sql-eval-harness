"""Run .NET tests with coverlet coverage and report the coverage of the changed lines.

The coverlet collector writes each report under a random directory of the results directory, a
path that recipes without shell syntax cannot name, so this script finds the reports.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPORT_NAME = "coverage.cobertura.xml"
DEFAULT_RESULTS = Path("TestResults")


def find_reports(results: Path) -> list[Path]:
    """Return the coverlet reports under the results directory in a stable order."""
    return sorted(results.glob(f"*/{REPORT_NAME}"))


def run_tests(results: Path, dotnet_args: list[str]) -> int:
    """Run dotnet test with coverage into a clean results directory."""
    # Stale reports from an earlier run would be counted as current coverage.
    shutil.rmtree(results, ignore_errors=True)
    command = [
        "dotnet",
        "test",
        *dotnet_args,
        "--collect",
        "XPlat Code Coverage",
        "--results-directory",
        str(results),
    ]
    return subprocess.run(command, check=False).returncode


def run_diff_cover(results: Path, compare_branch: str) -> int:
    """Report coverage of the lines changed since compare_branch with diff-cover."""
    reports = find_reports(results)
    if not reports:
        print(
            f"coverage: no {REPORT_NAME} under {results}; run the tests with coverage first",
            file=sys.stderr,
        )
        return 1
    command = ["diff-cover", *map(str, reports), f"--compare-branch={compare_branch}"]
    return subprocess.run(command, check=False).returncode


def main(argv: list[str] | None = None) -> int:
    """Dispatch to the test or the diff subcommand."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    commands = parser.add_subparsers(dest="command", required=True)
    test = commands.add_parser("test", help="run dotnet test with coverage")
    test.add_argument("dotnet_args", nargs=argparse.REMAINDER, help="arguments for dotnet test")
    diff = commands.add_parser("diff", help="report coverage of the changed lines")
    diff.add_argument("--compare-branch", default="origin/main")
    args = parser.parse_args(argv)

    if args.command == "test":
        dotnet_args = args.dotnet_args[1:] if args.dotnet_args[:1] == ["--"] else args.dotnet_args
        return run_tests(args.results, dotnet_args)
    return run_diff_cover(args.results, args.compare_branch)


if __name__ == "__main__":
    sys.exit(main())
