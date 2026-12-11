"""Fail when existing tests are modified or deleted without a justification in the PR body."""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from pathlib import Path

DEFAULT_PATTERNS = (
    "tests/*",
    "*/tests/*",
    "test_*.py",
    "*/test_*.py",
    "*_test.py",
    "conftest.py",
    "*/conftest.py",
    "!packages.lock.json",
    "!*/packages.lock.json",
)
SECTION_TITLE = "Test changes"
PLACEHOLDERS = frozenset({"", "-", "none", "n/a", "na", "no", "nothing", "tbd", "todo"})
HEADING_PATTERN = re.compile(r"^#{1,6}\s+(?P<title>.+?)\s*#*\s*$")
HTML_COMMENT_PATTERN = re.compile(r"<!--.*?-->", re.DOTALL)


def load_patterns(config: Path) -> list[str]:
    """Read the glob patterns that identify test files from pyproject.toml."""
    if not config.is_file():
        return list(DEFAULT_PATTERNS)
    with config.open("rb") as handle:
        data = tomllib.load(handle)
    patterns = data.get("tool", {}).get("check-test-changes", {}).get("patterns")
    if patterns is None:
        return list(DEFAULT_PATTERNS)
    if not isinstance(patterns, list) or not all(isinstance(item, str) for item in patterns):
        raise ValueError(f"{config}: [tool.check-test-changes] patterns must be a list of strings")
    return patterns


def is_test_path(path: str, patterns: Iterable[str]) -> bool:
    """Return whether a repository-relative POSIX path is a test file.

    A pattern starting with '!' excludes the paths it matches, whatever the other patterns say.
    """
    included = excluded = False
    for pattern in patterns:
        if pattern.startswith("!"):
            excluded = excluded or fnmatch.fnmatchcase(path, pattern[1:])
        else:
            included = included or fnmatch.fnmatchcase(path, pattern)
    return included and not excluded


def markdown_sections(body: str) -> dict[str, str]:
    """Map each lowercased markdown heading to its text, with HTML comments removed."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in HTML_COMMENT_PATTERN.sub("", body).splitlines():
        match = HEADING_PATTERN.match(line.strip())
        if match is not None:
            current = sections.setdefault(match.group("title").strip().lower(), [])
            continue
        if current is not None:
            current.append(line)
    return {title: "\n".join(lines).strip() for title, lines in sections.items()}


def justification_errors(body: str | None) -> list[str]:
    """Return why the body does not justify test changes; empty when it does."""
    if body is None:
        return ["no pull request description was provided (pass --body-file)"]
    text = markdown_sections(body).get(SECTION_TITLE.lower())
    if text is None:
        return [f"the pull request description has no '## {SECTION_TITLE}' section"]
    if text.lower().rstrip(".").strip() in PLACEHOLDERS:
        return [f"the '## {SECTION_TITLE}' section must explain why each test changed"]
    return []


def changed_tests(revision_range: str, patterns: Iterable[str]) -> list[tuple[str, str]]:
    """Return (status, path) for existing test files modified or deleted in the range."""
    base, _, head = revision_range.partition("..")
    head = head.lstrip(".") or "HEAD"
    for ref in (base, head):
        probe = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        if probe.returncode != 0:
            raise ValueError(f"ref '{ref}' does not exist; fetch it or pass another range")
    merge_base = _git("merge-base", base, head).strip()
    # Without --no-renames a renamed and edited test shows as R and escapes the M/D filter.
    output = _git(
        "diff", "--no-renames", "--diff-filter=MDT", "--name-status", "-z", merge_base, head
    )
    fields = [field for field in output.split("\x00") if field]
    pairs = zip(fields[0::2], fields[1::2], strict=True)
    pattern_list = list(patterns)
    return [(status, path) for status, path in pairs if is_test_path(path, pattern_list)]


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, check=True)
    return result.stdout.decode("utf-8")


def read_text_file(path: Path) -> str:
    """Decode UTF-8 with or without a BOM, or UTF-16 with a BOM, as Windows editors write."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def main(argv: list[str] | None = None) -> int:
    """Check a revision range for modified or deleted tests and their justification."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--range", dest="revision_range", default="origin/main..HEAD")
    parser.add_argument("--body-file", type=Path, help="file with the pull request description")
    parser.add_argument("--config", type=Path, default=Path("pyproject.toml"))
    args = parser.parse_args(argv)

    try:
        patterns = load_patterns(args.config)
        changes = changed_tests(args.revision_range, patterns)
        body = read_text_file(args.body_file) if args.body_file else None
    except (ValueError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"error: git exited with status {error.returncode}", file=sys.stderr)
        return 1

    if not changes:
        print(f"no existing test was modified or deleted in {args.revision_range}")
        return 0
    errors = justification_errors(body)
    stream = sys.stderr if errors else sys.stdout
    print(f"existing tests modified or deleted in {args.revision_range}:", file=stream)
    for status, path in changes:
        print(f"  {status} {path}", file=stream)
    for problem in errors:
        print(f"test changes: {problem}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
