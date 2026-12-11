"""Validate a pull request description against the repository template."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from check_commit_msg import ATTRIBUTION_PATTERNS, MAX_BODY_LINE_LENGTH
from check_no_emoji import find_emoji
from check_test_changes import markdown_sections, read_text_file

REQUIRED_SECTIONS = ("What", "Why", "How it was tested", "Test changes", "Risk", "Squash message")
SECTIONS_THAT_MAY_BE_EMPTY = frozenset({"test changes"})
SQUASH_SECTION = "squash message"
MAX_SQUASH_LINES = 5


def validate_pr_body(body: str) -> list[str]:
    """Return the violations of a pull request description."""
    errors = [str(finding) for finding in find_emoji(body, "body")]
    errors.extend(
        f"line {number}: attribution trailers and tool credits are not allowed"
        for number, line in enumerate(body.splitlines(), start=1)
        if any(pattern.search(line) for pattern in ATTRIBUTION_PATTERNS)
    )
    sections = markdown_sections(body)
    for title in REQUIRED_SECTIONS:
        key = title.lower()
        if key not in sections:
            errors.append(f"missing section '## {title}'")
        elif not sections[key] and key not in SECTIONS_THAT_MAY_BE_EMPTY:
            errors.append(f"section '## {title}' is empty")
    errors.extend(_squash_errors(sections.get(SQUASH_SECTION, "")))
    return errors


def _squash_errors(text: str) -> list[str]:
    # With squash merge this text becomes the commit body on main, so it follows the commit rules.
    lines = [line for line in text.splitlines() if line.strip()]
    errors: list[str] = []
    if len(lines) > MAX_SQUASH_LINES:
        errors.append(f"squash message has {len(lines)} lines; the maximum is {MAX_SQUASH_LINES}")
    for line in lines:
        offending = sorted({char for char in line if ord(char) > 127})
        if offending:
            codes = ", ".join(f"U+{ord(char):04X}" for char in offending)
            errors.append(f"squash message must be ASCII: {codes}")
        if len(line) > MAX_BODY_LINE_LENGTH:
            errors.append(
                f"squash message line is {len(line)} characters; the maximum is "
                f"{MAX_BODY_LINE_LENGTH}"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    """Validate the pull request description stored in a file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("body_file", type=Path, help="file with the pull request description")
    args = parser.parse_args(argv)
    try:
        body = read_text_file(args.body_file)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    errors = validate_pr_body(body)
    for problem in errors:
        print(f"pull request body: {problem}", file=sys.stderr)
    if not errors:
        print("pull request body follows the template")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
