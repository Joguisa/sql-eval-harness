# ADR 0012: Format edited files in a PostToolUse hook that never blocks

- Status: accepted
- Date: 2026-12-10

## Context

Agents often write code that is correct but not formatted, and the format gate then fails
`check` late. The specification asks for a PostToolUse hook that formats the edited file per
variant: ruff for Python and `dotnet format` for .NET. A generated .NET project also has Python
files (the guardrail scripts and hooks), so the choice is per file, not per project.

The Claude Code hooks documentation (checked on 2026-12-10) states: PostToolUse runs after the
tool succeeded and cannot block it; the input carries `tool_input.file_path` for `Edit` and
`Write`; Claude never sees stderr from a hook that exits with 0; `onFailure` sets whether the
action goes ahead when the hook fails. `MultiEdit` is not documented as a tool name. Edits made
through a shell command do not trigger an `Edit|Write` matcher.

Measured on the development machine with a warm build: `dotnet format whitespace --folder
--include <file>` took 1.2 seconds; a full `dotnet format <solution> --no-restore --include
<file>` took 4.6 seconds and depends on a previous restore.

## Decision

`.claude/hooks/post_tool_use.py` runs on `Edit|Write` with `onFailure: "continue"`, and always
exits with 0.

- A `.py` or `.pyi` file is formatted with the pinned `ruff format --force-exclude`, so the
  nearest ruff configuration applies and excluded files stay untouched.
- A `.cs` file is formatted with `dotnet format whitespace --folder --include <file>` from the
  nearest directory with a `global.json` or a solution, so the SDK that `global.json` selects is
  used. Whitespace only: no restore, no build, and no interaction with the locked restore.
- Files outside the project directory, missing files, and other extensions are ignored.
- When a formatter fails or times out, the hook returns `additionalContext` so the agent knows
  the file was not formatted; the edit itself is never affected.

## Alternatives

- **Full `dotnet format` with analyzer and style fixes**: closer to the gate, but four times
  slower, it needs a restore, and it can rewrite code beyond the edited lines' formatting.
- **`ruff check --fix` as well**: lint fixes change behavior-relevant code such as imports;
  they stay an explicit step (`uv run just format`).
- **A FileChanged hook**: it also catches shell edits, but it fires for files changed by any
  process, including the formatters themselves and builds.
- **Failing with exit code 2 on a formatter error**: it shows the error to the agent, but a
  failure of the tooling is not a fault of the edit; the gate still reports unformatted code.

## Consequences

- The `.NET` hook fixes whitespace only; style findings such as an unused `using` remain errors
  of the build, and `dotnet format --verify-no-changes` still checks both in `check`.
- Shell edits are not formatted; the format gate in `check` catches them.
- Every edit of a `.cs` file costs about a second; a slower machine or a cold SDK could approach
  the 60 second timeout, after which the hook gives up without blocking.
- The settings change applies only to sessions started after it is merged; the ConfigChange hook
  (ADR 0004) blocks reloads during a session.
