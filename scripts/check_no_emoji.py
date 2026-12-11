"""Fail when tracked text files contain emoji."""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

EMOJI_RANGES = (
    (0x231A, 0x231B),
    (0x23E9, 0x23F3),
    (0x23F8, 0x23FA),
    (0x2600, 0x27BF),  # miscellaneous symbols and dingbats
    (0x2B05, 0x2B07),
    (0x2B1B, 0x2B1C),
    (0x2B50, 0x2B50),
    (0x2B55, 0x2B55),
    (0x3030, 0x3030),
    (0x303D, 0x303D),
    (0x3297, 0x3297),
    (0x3299, 0x3299),
    (0x20E3, 0x20E3),  # combining enclosing keycap
    (0xFE0F, 0xFE0F),  # variation selector 16 exists only to request emoji presentation
    (0x1F000, 0x1FAFF),  # pictographs, emoticons, transport, flags, skin tones
    (0xE0020, 0xE007F),  # tag sequences used by subdivision flags
)
BINARY_SNIFF_BYTES = 8192


@dataclass(frozen=True)
class Finding:
    """An emoji code point found in a file."""

    path: str
    line: int
    column: int
    code_point: int

    def __str__(self) -> str:
        return f"{self.path}:{self.line}:{self.column}: emoji U+{self.code_point:04X}"


def is_emoji(char: str) -> bool:
    """Return whether a single character is an emoji code point."""
    code_point = ord(char)
    return any(start <= code_point <= end for start, end in EMOJI_RANGES)


def find_emoji(text: str, path: str) -> Iterator[Finding]:
    """Yield every emoji code point in the text with its 1-based position."""
    for line_number, line in enumerate(text.splitlines(), start=1):
        for column, char in enumerate(line, start=1):
            if is_emoji(char):
                yield Finding(path, line_number, column, ord(char))


def load_excludes(config: Path) -> list[str]:
    """Read the glob patterns of files allowed to contain emoji from pyproject.toml."""
    if not config.is_file():
        return []
    with config.open("rb") as handle:
        data = tomllib.load(handle)
    patterns = data.get("tool", {}).get("check-no-emoji", {}).get("exclude", [])
    if not isinstance(patterns, list) or not all(isinstance(item, str) for item in patterns):
        raise ValueError(f"{config}: [tool.check-no-emoji] exclude must be a list of strings")
    return patterns


def scan(paths: Iterable[str], excludes: list[str]) -> list[Finding]:
    """Scan text files, skipping binary, non-UTF-8, missing, and excluded files."""
    findings: list[Finding] = []
    for path in paths:
        posix_path = Path(path).as_posix()
        if any(fnmatch.fnmatch(posix_path, pattern) for pattern in excludes):
            continue
        text = _read_text(Path(path))
        if text is not None:
            findings.extend(find_emoji(text, posix_path))
    return findings


def _read_text(path: Path) -> str | None:
    if not path.is_file():
        return None
    data = path.read_bytes()
    if b"\x00" in data[:BINARY_SNIFF_BYTES]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _tracked_files() -> list[str]:
    result = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True)
    return [name for name in result.stdout.decode("utf-8").split("\x00") if name]


def main(argv: list[str] | None = None) -> int:
    """Scan the given files, or every tracked file when none is given."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", help="files to scan; defaults to git ls-files")
    parser.add_argument("--config", type=Path, default=Path("pyproject.toml"))
    args = parser.parse_args(argv)

    try:
        excludes = load_excludes(args.config)
        paths = args.paths or _tracked_files()
    except (ValueError, tomllib.TOMLDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"error: git ls-files exited with status {error.returncode}", file=sys.stderr)
        return 1

    findings = scan(paths, excludes)
    for finding in findings:
        print(finding, file=sys.stderr)
    print(f"scanned {len(paths)} file(s), found {len(findings)} emoji")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
