# ADR 0001: Task logic lives in a justfile and Python scripts, not in CI YAML

- Status: accepted
- Date: 2026-12-08

## Context

The template must run the same quality gates locally, in GitHub Actions, and in Azure Pipelines.
If the gate logic lives in CI YAML, the two platforms drift apart and developers cannot reproduce
a CI failure on their machine.

The original design assumed `make` and bash scripts. The primary development machine runs
Windows with PowerShell, where neither `make` nor `just` is installed by default and bash scripts
need Git Bash or WSL. Linux CI runners have the opposite defaults.

## Decision

1. Every gate is a recipe in the `justfile` (`format-check`, `lint`, `typecheck`, `test`,
   `emoji`, `commits`, `variant-python`, and the aggregate `check`). CI files stay thin
   wrappers that install dependencies and call `just check`.
2. `just` replaces `make` as the task runner. It is pinned as the `rust-just` development
   dependency in `uv.lock`, so `uv sync` provides the same version on every platform and no
   global installation is needed. Recipes run as `uv run just <recipe>`.
3. Recipes are single `uv run ...` commands with no shell syntax, so they behave the same under
   `sh` on Linux and PowerShell on Windows (`set windows-shell` in the `justfile`).
4. Scripts are written in Python with the standard library only. This includes the scripts the
   specification describes as bash (`scripts/bootstrap`, `scripts/setup_repo`), which will be
   Python when their milestones arrive.
5. Git hooks run through pre-commit with `local` hooks that call `uv run --frozen`, so hooks,
   recipes, and CI use the tool versions from a single lock file.

## Alternatives

- **GNU make.** Standard on Linux and macOS, but requires an extra installation on Windows and
  its recipes depend on a POSIX shell. Rejected for cross-platform parity.
- **just installed globally** (winget, scoop, or `uv tool install`). Works, but the version is
  not pinned by the repository and every machine and CI image needs a separate install step.
- **PowerShell scripts.** Available on Linux through `pwsh`, but not installed on most CI images
  by default and unfamiliar to many contributors.
- **A pure Python task runner** (for example `scripts/tasks.py`, nox, or invoke). Avoids a second
  tool, but a custom runner is code to maintain, and nox or invoke add dependencies with more
  surface than a single binary.

## Consequences

- Commands are slightly longer (`uv run just check` instead of `make check`). Contributors may
  install `just` globally for convenience; the pinned version remains the reference.
- `uv` is the only prerequisite for working on the repository.
- The `make` targets named in the specification map one to one to `just` recipes. Targets for
  later milestones (`coverage-diff`, `arch`, `security`) are added with those milestones rather
  than stubbed.
- Revisit if `rust-just` stops publishing wheels for a supported platform.
