"""Verify that the installed Claude Code supports every setting the guardrails rely on."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys

MINIMUM_VERSION = (2, 1, 295)
VERSION_PATTERN = re.compile(r"^\s*(\d+)\.(\d+)\.(\d+)\b")


def parse_version(text: str) -> tuple[int, int, int] | None:
    """Return the version from `claude --version` output, or None when it is not recognized."""
    match = VERSION_PATTERN.match(text)
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def version_errors(text: str) -> list[str]:
    """Return the problems with the version reported by `claude --version`."""
    version = parse_version(text)
    minimum = ".".join(map(str, MINIMUM_VERSION))
    if version is None:
        return [f"cannot read the version from {text.strip()!r}; expected at least {minimum}"]
    if version < MINIMUM_VERSION:
        found = ".".join(map(str, version))
        return [
            f"Claude Code {found} is older than {minimum}; hooks with onFailure would not "
            "block on failure. Run 'claude update'"
        ]
    return []


def installed_version_text(executable: str) -> str | None:
    """Return the output of `claude --version`, or None when Claude Code is not installed."""
    path = shutil.which(executable)
    if path is None:
        return None
    result = subprocess.run(
        [path, "--version"], capture_output=True, text=True, check=False, timeout=60
    )
    return result.stdout or result.stderr


def main(argv: list[str] | None = None) -> int:
    """Check the installed Claude Code version; skip when it is not installed unless required."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", default="claude", help="Claude Code command to query")
    parser.add_argument(
        "--require", action="store_true", help="fail when Claude Code is not installed"
    )
    args = parser.parse_args(argv)

    text = installed_version_text(args.executable)
    if text is None:
        if args.require:
            print(f"claude version: '{args.executable}' was not found on PATH", file=sys.stderr)
            return 1
        # CI runners and contributors without Claude Code have no agent settings to protect.
        print(f"claude version check skipped: '{args.executable}' is not installed")
        return 0
    errors = version_errors(text)
    for error in errors:
        print(f"claude version: {error}", file=sys.stderr)
    if not errors:
        found = ".".join(map(str, parse_version(text) or ()))
        print(f"Claude Code {found} meets the minimum version")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
