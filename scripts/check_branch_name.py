"""Validate branch names against the type/short-kebab-description convention."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys

from check_commit_msg import ALLOWED_TYPES

DEFAULT_BRANCH = "main"
MAX_DESCRIPTION_LENGTH = 50
DESCRIPTION_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def validate_branch_name(name: str) -> list[str]:
    """Return the violations of a branch name; the default branch is always a violation."""
    if name == DEFAULT_BRANCH:
        return [f"work must happen on a feature branch, not on '{DEFAULT_BRANCH}'"]
    branch_type, separator, description = name.partition("/")
    if not separator:
        return [f"branch '{name}' must follow 'type/short-kebab-description'"]
    errors: list[str] = []
    if branch_type not in ALLOWED_TYPES:
        errors.append(f"unknown type '{branch_type}'; allowed: {', '.join(ALLOWED_TYPES)}")
    if not DESCRIPTION_PATTERN.match(description):
        errors.append(
            f"description '{description}' must be lowercase kebab-case "
            "(letters, digits, single hyphens)"
        )
    if len(description) > MAX_DESCRIPTION_LENGTH:
        errors.append(
            f"description is {len(description)} characters; the maximum is {MAX_DESCRIPTION_LENGTH}"
        )
    return errors


def current_branch() -> str | None:
    """Return the checked-out branch name, or None on a detached HEAD."""
    result = subprocess.run(
        ["git", "symbolic-ref", "--quiet", "--short", "HEAD"], capture_output=True, check=False
    )
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8").strip()


def main(argv: list[str] | None = None) -> int:
    """Validate the given branch name, or the current branch when none is given."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?", help="branch name; defaults to the current branch")
    args = parser.parse_args(argv)

    name = args.name
    if name is None:
        name = current_branch()
        # The owner works on main and CI checks out a detached merge ref; neither is a feature
        # branch, so the convention does not apply to them.
        if name is None or name == DEFAULT_BRANCH:
            print(f"branch check skipped: {name or 'detached HEAD'} is not a feature branch")
            return 0
    errors = validate_branch_name(name)
    for error in errors:
        print(f"branch: {error}", file=sys.stderr)
    if not errors:
        print(f"branch '{name}' follows the convention")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
