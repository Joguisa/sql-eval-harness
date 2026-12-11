"""Claude Code PostToolUse hook: format the file that an Edit or Write call just changed.

Python files go through `ruff format`, C# files through `dotnet format whitespace`. The hook
never blocks and always exits with 0: the edit already happened, and the format gate in `check`
still catches what the hook could not fix. A formatter failure reaches the agent as
`additionalContext`. See ADR 0012.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

# Below the 60 second hook timeout in .claude/settings.json, so the hook reports a slow formatter
# instead of being killed silently.
FORMATTER_TIMEOUT_SECONDS = 45
PYTHON_SUFFIXES = frozenset({".py", ".pyi"})
CSHARP_SUFFIXES = frozenset({".cs"})


def edited_file(payload: object, project_dir: Path) -> Path | None:
    """Return the edited file when it is an existing file inside the project, else None."""
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    raw = tool_input.get("file_path")
    if not isinstance(raw, str) or not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = project_dir / path
    path = path.resolve()
    if not path.is_relative_to(project_dir.resolve()) or not path.is_file():
        return None
    return path


def dotnet_root(path: Path, project_dir: Path) -> Path | None:
    """Return the nearest directory up to the project root that holds a global.json or solution.

    Running there makes the SDK that global.json selects format the file.
    """
    top = project_dir.resolve()
    for directory in path.parents:
        if (directory / "global.json").is_file() or any(directory.glob("*.sln*")):
            return directory
        if directory == top:
            break
    return None


def formatter_command(path: Path, project_dir: Path) -> tuple[list[str], Path] | None:
    """Return the formatter command and its working directory for the file, if any."""
    if path.suffix in PYTHON_SUFFIXES:
        # --force-exclude keeps files that the nearest ruff configuration excludes untouched.
        command = [sys.executable, "-m", "ruff", "format", "--force-exclude", "--quiet", str(path)]
        return command, project_dir
    if path.suffix in CSHARP_SUFFIXES:
        root = dotnet_root(path, project_dir)
        if root is None:
            return None
        include = path.relative_to(root).as_posix()
        return ["dotnet", "format", "whitespace", ".", "--folder", "--include", include], root
    return None


def run_formatter(command: list[str], cwd: Path) -> str | None:
    """Run the formatter and return why it failed, or None when it succeeded."""
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            timeout=FORMATTER_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"timed out after {FORMATTER_TIMEOUT_SECONDS} seconds"
    except OSError as error:
        return str(error)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
        return f"exit code {result.returncode}: {detail[-500:]}"
    return None


def main() -> int:
    """Format the file named in one PostToolUse event from stdin; always exit with 0."""
    try:
        payload: object = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except ValueError:
        return 0
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    project_dir = Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd or Path.cwd())
    path = edited_file(payload, project_dir)
    plan = formatter_command(path, project_dir) if path is not None else None
    if plan is None:
        return 0
    problem = run_formatter(*plan)
    if problem is not None:
        message = f"The formatter hook could not format {path}: {problem}"
        output = {
            "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}
        }
        sys.stdout.write(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
