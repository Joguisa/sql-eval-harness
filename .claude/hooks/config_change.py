"""Claude Code ConfigChange hook: refuse to reload project and local settings mid-session.

The guardrails live in those settings, so a session keeps the ones it started with. Exit code 2
blocks the reload; changes take effect when a new session starts. See ADR 0004.
"""

from __future__ import annotations

import json
import sys

BLOCK_EXIT_CODE = 2
GUARDED_SOURCES = frozenset({"project_settings", "local_settings"})


def should_block(payload: object) -> bool:
    """Return True unless the event is a well-formed change to an unguarded source."""
    if not isinstance(payload, dict):
        return True
    source = payload.get("source")
    if not isinstance(source, str):
        return True
    return source in GUARDED_SOURCES


def main() -> int:
    """Read one ConfigChange event from stdin and decide whether to block the reload."""
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        payload: object = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except ValueError:
        payload = None
    if not should_block(payload):
        return 0
    print(
        "Blocked by the repository guardrails (.claude/hooks/config_change.py): project and "
        "local settings are not reloaded during a session. Restart Claude Code to apply them.",
        file=sys.stderr,
    )
    return BLOCK_EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
