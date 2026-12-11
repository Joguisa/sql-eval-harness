"""Run the PostToolUse formatter hook as Claude Code does: JSON on stdin, never blocking."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from post_tool_use import dotnet_root, edited_file, formatter_command

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "post_tool_use.py"
# The .NET code sits in variants/dotnet in the template and at the root of a generated .NET
# project; a generated Python project has none, and may run on a machine without the SDK.
DOTNET_DIR = next(
    (path for path in (ROOT, ROOT / "variants" / "dotnet") if (path / "global.json").is_file()),
    None,
)
needs_dotnet = pytest.mark.skipif(DOTNET_DIR is None, reason="this project has no .NET code")
ANY_GLOBAL_JSON = '{"sdk": {"version": "10.0.400", "rollForward": "latestPatch"}}\n'

UNFORMATTED_PYTHON = "def f( x ):\n  return x\n"
FORMATTED_PYTHON = "def f(x):\n    return x\n"
UNFORMATTED_CSHARP = (
    "namespace N;\n\npublic   static class C\n{\n  public static int One()=>1;\n}\n"
)
FORMATTED_CSHARP = (
    "namespace N;\n\npublic static class C\n{\n    public static int One() => 1;\n}\n"
)


def run_hook(payload: object, project: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=raw,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def event(path: Path | str, tool: str = "Write") -> dict[str, Any]:
    return {
        "session_id": "test",
        "hook_event_name": "PostToolUse",
        "tool_name": tool,
        "tool_input": {"file_path": str(path), "content": "ignored"},
        "tool_response": {"filePath": str(path), "type": "update"},
    }


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def test_python_file_is_formatted(tmp_path: Path) -> None:
    source = write(tmp_path / "pkg" / "mod.py", UNFORMATTED_PYTHON)
    result = run_hook(event(source, "Edit"), tmp_path)
    assert result.returncode == 0
    assert result.stdout == ""
    assert source.read_text(encoding="utf-8") == FORMATTED_PYTHON


def test_relative_path_is_resolved_against_the_project(tmp_path: Path) -> None:
    source = write(tmp_path / "mod.py", UNFORMATTED_PYTHON)
    assert run_hook(event("mod.py"), tmp_path).returncode == 0
    assert source.read_text(encoding="utf-8") == FORMATTED_PYTHON


def test_file_excluded_by_ruff_configuration_is_untouched(tmp_path: Path) -> None:
    write(tmp_path / "pyproject.toml", '[tool.ruff]\nextend-exclude = ["vendor"]\n')
    source = write(tmp_path / "vendor" / "lib.py", UNFORMATTED_PYTHON)
    assert run_hook(event(source), tmp_path).returncode == 0
    assert source.read_text(encoding="utf-8") == UNFORMATTED_PYTHON


def test_file_outside_the_project_is_untouched(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    source = write(tmp_path / "elsewhere.py", UNFORMATTED_PYTHON)
    assert run_hook(event(source), project).returncode == 0
    assert source.read_text(encoding="utf-8") == UNFORMATTED_PYTHON


@needs_dotnet
def test_csharp_file_is_formatted_with_the_sdk_of_global_json(tmp_path: Path) -> None:
    assert DOTNET_DIR is not None
    shutil.copy(DOTNET_DIR / "global.json", tmp_path / "global.json")
    source = write(tmp_path / "src" / "C.cs", UNFORMATTED_CSHARP)
    result = run_hook(event(source, "Edit"), tmp_path)
    assert result.returncode == 0
    assert result.stdout == ""
    assert source.read_text(encoding="utf-8") == FORMATTED_CSHARP


def test_formatter_failure_is_reported_without_blocking(tmp_path: Path) -> None:
    write(tmp_path / "global.json", '{"sdk": {"version": "99.0.100", "rollForward": "disable"}}\n')
    source = write(tmp_path / "C.cs", UNFORMATTED_CSHARP)
    result = run_hook(event(source), tmp_path)
    assert result.returncode == 0
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PostToolUse"
    assert "could not format" in output["additionalContext"]
    assert source.read_text(encoding="utf-8") == UNFORMATTED_CSHARP


def test_missing_formatter_is_reported_without_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "global.json", ANY_GLOBAL_JSON)
    source = write(tmp_path / "C.cs", UNFORMATTED_CSHARP)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    result = run_hook(event(source), tmp_path)
    assert result.returncode == 0
    assert (
        "could not format" in json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    )


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        "[]",
        {"tool_name": "Write"},
        {"tool_input": "x"},
        {"tool_input": {"file_path": ""}},
        {"tool_input": {"file_path": 7}},
    ],
)
def test_malformed_events_are_ignored(tmp_path: Path, payload: object) -> None:
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    result = run_hook(raw, tmp_path)
    assert result.returncode == 0
    assert result.stdout == ""


def test_other_files_and_missing_files_are_ignored(tmp_path: Path) -> None:
    notes = write(tmp_path / "notes.md", "#  Title\n")
    assert formatter_command(notes, tmp_path) is None
    assert edited_file(event(tmp_path / "missing.py"), tmp_path) is None
    assert run_hook(event(notes), tmp_path).stdout == ""


def test_csharp_without_global_json_or_solution_is_ignored(tmp_path: Path) -> None:
    source = write(tmp_path / "C.cs", UNFORMATTED_CSHARP)
    assert formatter_command(source, tmp_path) is None
    assert run_hook(event(source), tmp_path).stdout == ""
    assert source.read_text(encoding="utf-8") == UNFORMATTED_CSHARP


def test_dotnet_root_stops_at_the_project_directory(tmp_path: Path) -> None:
    project = tmp_path / "project"
    write(tmp_path / "global.json", ANY_GLOBAL_JSON)
    source = write(project / "src" / "C.cs", UNFORMATTED_CSHARP)
    assert dotnet_root(source, project) is None
    write(project / "App.slnx", "<Solution />\n")
    assert dotnet_root(source, project) == project


@needs_dotnet
def test_project_csharp_files_use_the_directory_of_global_json() -> None:
    assert DOTNET_DIR is not None
    source = DOTNET_DIR / "src" / "App" / "Domain" / "Slug.cs"
    plan = formatter_command(source, ROOT)
    assert plan is not None
    command, cwd = plan
    assert cwd == DOTNET_DIR
    assert command[-2:] == ["--include", "src/App/Domain/Slug.cs"]
