"""Validate commit messages and pull request titles against the repository conventions."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ALLOWED_TYPES = ("feat", "fix", "refactor", "test", "docs", "chore", "ci", "build", "perf")
MAX_HEADER_LENGTH = 72
MAX_BODY_LINE_LENGTH = 100
# The squash merge appends " (#N)" to the pull request title and the title cannot know N when it is
# written, so it reserves room for a four-digit number. The title is the squash header (ADR 0031).
SQUASH_SUFFIX_RESERVE = len(" (#9999)")
MAX_TITLE_LENGTH = MAX_HEADER_LENGTH - SQUASH_SUFFIX_RESERVE

HEADER_PATTERN = re.compile(
    r"^(?P<type>[a-z]+)(?:\((?P<scope>[a-z0-9][a-z0-9._/-]*)\))?(?P<breaking>!)?: (?P<desc>.+)$"
)
# The bot's branch commits are exempt from the two length rules only. The address is the author's,
# which any committer can set, so the exempt rules must stay cosmetic (ADR 0032).
DEPENDABOT_AUTHOR = re.compile(r"^[0-9]+\+dependabot\[bot\]@users\.noreply\.github\.com$")
# GitHub adds this suffix on squash; such a header reaches main, so it keeps the limit.
SQUASH_SUFFIX = re.compile(r" \(#[0-9]+\)$")
SCISSORS_LINE = "# ------------------------ >8 ------------------------"

ATTRIBUTION_PATTERNS = (
    re.compile(r"^\s*co-authored-by\s*:", re.IGNORECASE),
    re.compile(r"^\s*(generated|assisted|created|written)[ -]by\s*:", re.IGNORECASE),
    re.compile(r"^\W*generated with\b", re.IGNORECASE),
)

# A small denylist catches the most common non-imperative openings without the false positives
# that a suffix rule ("-ed", "-s") produces on verbs such as "process" or "address".
NON_IMPERATIVE_WORDS = frozenset(
    {
        "added", "adds", "adding",
        "fixed", "fixes", "fixing",
        "updated", "updates", "updating",
        "removed", "removes", "removing",
        "changed", "changing",
        "created", "creates", "creating",
        "deleted", "deletes", "deleting",
        "implemented", "implements", "implementing",
        "refactored", "refactors", "refactoring",
        "improved", "improves", "improving",
        "renamed", "renames", "renaming",
        "moved", "moves", "moving",
    }
)  # fmt: skip


def strip_git_comments(message: str) -> str:
    """Remove the scissors section and comment lines that git strips before committing."""
    kept: list[str] = []
    for line in message.splitlines():
        if line == SCISSORS_LINE:
            break
        if line.startswith("#"):
            continue
        kept.append(line)
    return "\n".join(kept).strip("\n")


def validate_header(header: str, *, check_length: bool = True) -> list[str]:
    """Return the violations of a commit header or pull request title."""
    errors = _non_ascii_errors(header)
    if check_length and len(header) > MAX_HEADER_LENGTH:
        errors.append(f"header is {len(header)} characters; the maximum is {MAX_HEADER_LENGTH}")
    match = HEADER_PATTERN.match(header)
    if match is None:
        errors.append(
            "header must follow 'type(scope): description' with an optional '!' before ':'"
        )
        return errors
    commit_type = match.group("type")
    if commit_type not in ALLOWED_TYPES:
        errors.append(f"unknown type '{commit_type}'; allowed: {', '.join(ALLOWED_TYPES)}")
    errors.extend(_description_errors(match.group("desc")))
    return errors


def validate_title(title: str, *, check_length: bool = True) -> list[str]:
    """Return the violations of a pull request title, which must leave room for ' (#N)'."""
    errors = validate_header(title, check_length=check_length)
    if check_length and MAX_TITLE_LENGTH < len(title) <= MAX_HEADER_LENGTH:
        errors.append(
            f"title is {len(title)} characters; the maximum is {MAX_TITLE_LENGTH} so that the "
            f"squash suffix ' (#N)' keeps the commit header within {MAX_HEADER_LENGTH}"
        )
    return errors


def validate_hook_message(message: str) -> list[str]:
    """Return the violations of a message as the commit-msg hook receives it.

    The hook cannot tell whether git will strip comment lines afterwards: git strips them when the
    message was edited in an editor and keeps them with -m or -F. Comment lines are therefore
    ignored here, and range mode validates the stored message verbatim to close that gap.
    """
    return validate_message(strip_git_comments(message))


def is_dependabot_author(email: str) -> bool:
    """Tell whether a commit author address is the Dependabot noreply address."""
    return DEPENDABOT_AUTHOR.fullmatch(email) is not None


def validate_message(
    message: str, *, check_body_width: bool = True, check_header_length: bool = True
) -> list[str]:
    """Return the violations of a commit message exactly as it is stored.

    Each check_ flag set to False skips only that length rule; every other rule still applies.
    """
    cleaned = message.strip("\n")
    if not cleaned.strip():
        return ["commit message is empty"]
    lines = cleaned.splitlines()
    errors = validate_header(lines[0], check_length=check_header_length)
    body_lines = lines[1:]
    if body_lines and body_lines[0].strip():
        errors.append("the header must be followed by a blank line")
    for number, line in enumerate(body_lines, start=2):
        errors.extend(f"line {number}: {error}" for error in _non_ascii_errors(line))
        if check_body_width and len(line) > MAX_BODY_LINE_LENGTH:
            errors.append(
                f"line {number} is {len(line)} characters; the maximum is {MAX_BODY_LINE_LENGTH}"
            )
    errors.extend(_attribution_errors(lines))
    return errors


def _validate_commit(message: str, author_email: str) -> list[str]:
    if not is_dependabot_author(author_email):
        return validate_message(message)
    header = next(iter(message.strip("\n").splitlines()), "")
    squashed = SQUASH_SUFFIX.search(header.rstrip()) is not None
    return validate_message(message, check_body_width=False, check_header_length=squashed)


def _description_errors(description: str) -> list[str]:
    errors: list[str] = []
    if description != description.strip():
        errors.append("description must not start or end with whitespace")
    if description[:1].isupper():
        errors.append("description must start with a lowercase letter")
    if description.endswith("."):
        errors.append("description must not end with a period")
    first_word = description.split(maxsplit=1)[0].lower() if description.strip() else ""
    if first_word in NON_IMPERATIVE_WORDS:
        errors.append(f"description must use the imperative mood, not '{first_word}'")
    return errors


def _non_ascii_errors(text: str) -> list[str]:
    offending = sorted({char for char in text if ord(char) > 127})
    if not offending:
        return []
    codes = ", ".join(f"U+{ord(char):04X}" for char in offending)
    return [f"non-ASCII characters are not allowed: {codes}"]


def _attribution_errors(lines: list[str]) -> list[str]:
    return [
        f"line {number}: attribution trailers and tool credits are not allowed"
        for number, line in enumerate(lines, start=1)
        if any(pattern.search(line) for pattern in ATTRIBUTION_PATTERNS)
    ]


def _read_message_file(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"{path} is not valid UTF-8 at byte {error.start}") from error


def _commits_in_range(revision_range: str) -> list[tuple[str, str, str]]:
    base = revision_range.split("..", maxsplit=1)[0]
    if base:
        probe = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        if probe.returncode != 0:
            raise ValueError(f"base ref '{base}' does not exist; fetch it or pass another range")
    result = subprocess.run(
        ["git", "log", "--no-merges", "--format=%H%x00%ae%x00%B%x00", revision_range],
        capture_output=True,
        check=True,
    )
    fields = result.stdout.decode("utf-8", errors="replace").split("\x00")
    return [
        (fields[index].strip(), fields[index + 1].strip(), fields[index + 2])
        for index in range(0, len(fields) - 2, 3)
        if fields[index].strip()
    ]


def _report(label: str, errors: list[str]) -> None:
    for error in errors:
        print(f"{label}: {error}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """Validate a commit message file, a revision range, or a pull request title."""
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("message_file", nargs="?", type=Path, help="file with a commit message")
    group.add_argument("--range", dest="revision_range", help="git revision range, e.g. A..B")
    group.add_argument("--title", help="pull request title")
    parser.add_argument(
        "--ignore-title-length",
        action="store_true",
        help="with --title, skip the length limits, for titles the author cannot choose",
    )
    args = parser.parse_args(argv)
    if args.ignore_title_length and args.title is None:
        parser.error("--ignore-title-length needs --title")

    try:
        if args.title is not None:
            errors = validate_title(args.title, check_length=not args.ignore_title_length)
            _report("title", errors)
            failed = bool(errors)
        elif args.revision_range is not None:
            failed = False
            commits = _commits_in_range(args.revision_range)
            for sha, author_email, message in commits:
                errors = _validate_commit(message, author_email)
                _report(sha[:12], errors)
                failed = failed or bool(errors)
            print(f"checked {len(commits)} commit(s) in {args.revision_range}")
        else:
            errors = validate_hook_message(_read_message_file(args.message_file))
            _report("commit message", errors)
            failed = bool(errors)
    except subprocess.CalledProcessError as error:
        print(f"error: git exited with status {error.returncode}", file=sys.stderr)
        return 1
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
