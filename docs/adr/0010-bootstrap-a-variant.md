# ADR 0010: Bootstrap a project by keeping one variant and removing the template parts

- Status: accepted
- Date: 2026-12-10

## Context

The template carries two variants, `variants/python/` and `variants/dotnet/`, plus parts that
only make sense in the template: the variant recipes, the milestone table, and the bootstrap
itself. A project created with "Use this template" gets all of it. The specification asks for a
`scripts/bootstrap` that copies the chosen variant to the root and removes the other, and for
template CI that generates each variant in an empty directory and runs its `check`.

Constraints:

- The owner works on Windows and CI runs on Linux; recipes have no shell syntax (ADR 0001).
- The required checks are a contract between `ci.yml`, `codeql.yml`, and `REQUIRED_CHECKS` in
  `scripts/setup_repo.py`; `tests/test_setup_repo.py` asserts it. The template keeps its six
  checks, and the owner decided that a generated .NET project also scans C# with CodeQL and
  requires a seventh check, `codeql (csharp)`.
- A generated project keeps the guardrails: the checker scripts, the hooks, their tests, CI,
  and the inherited ADRs. The .NET variant still needs uv and Python for them (ADR 0009).

GitHub documentation, checked on 2026-12-10 ("CodeQL code scanning for compiled languages" and
"CodeQL build options and steps for compiled languages"): `build-mode: none` is supported for
C#, is what default setup uses for C#, restores dependencies from the project files,
`global.json`, and `nuget.config` without building, and needs access to the public NuGet feed or
a private one. Its accuracy is listed as "Good", against "Best" for a manual build.

## Decision

`scripts/bootstrap.py`, run as `uv run just bootstrap <python|dotnet>`, turns the template into
a project of one variant, either in place or in an empty `--target` directory.

1. **Platform.** A standard library Python script behind a `just` recipe, like every other task
   (ADR 0001); it runs unchanged on Windows and Linux. The `.py` suffix, unlike the
   specification's `scripts/bootstrap`, lets ruff, mypy, and pytest cover it.
2. **Modes.** In place, it requires a clean git working tree, so `git status` shows every
   change and `git restore .` followed by `git clean -fd` undoes it. With `--target`, it copies
   the template's tracked files and its untracked files that are not ignored into a directory
   that is missing or empty, and transforms the copy; build output, virtual environments, and
   caches are never copied.
3. **Run once.** It refuses to run when `variants/` is missing, which is the state it leaves; it
   also deletes itself. A second run is an error, not a no-op, so a partly edited project is
   never transformed twice.
4. **What it removes.** `variants/`, the other variant's files, `scripts/bootstrap.py` and its
   tests, the template recipes (`variant.just` is replaced by the variant's own), the template
   README (replaced by the variant's), and the milestone log of `docs/AGENT_WORKFLOW.md`. A Python
   project also loses the .NET scripts, their tests, and the .NET rules file. Inherited ADRs stay;
   the generated README lists them as inherited, and the project's own ADRs continue the
   numbering.
5. **What it changes.** Each change is an explicit replacement that must match exactly once, so a
   template edit that moves an anchor fails the bootstrap tests instead of producing a broken
   project:
   - Python: the variant's `src/` and tests move to the root; `pyproject.toml` adds `src` to the
     ruff, mypy, pytest, and coverage paths; the project name changes in `pyproject.toml` and in
     the root entry of `uv.lock`, which `uv lock --check --offline` accepts.
   - .NET: the variant's solution, props, `global.json`, `src/`, and `tests/` move to the root;
     its `.editorconfig` sections are appended to the root one; `codeql.yml` adds `csharp` to
     the language matrix with the shared `build-mode: none`; `REQUIRED_CHECKS` adds
     `codeql (csharp)`; Dependabot watches NuGet at the root.
6. **Template tests.** The variants are tested inside the template by the `variant-python` and
   `variant-dotnet` recipes. Generation is tested by `tests/test_bootstrap_generated.py`, marked
   `generated`: it bootstraps each variant into an empty temporary directory, creates a git
   repository with an `origin/main` ref, and runs the generated `uv run just check`. The
   `generated` recipe runs it inside the template's `check`, so it needs no new CI job and the
   template's required checks keep their names. Faster unit tests assert the file changes,
   including that the generated `REQUIRED_CHECKS` equals the generated job names.

## Alternatives

- **A shell or PowerShell script**: two scripts to keep equal, and neither is linted or tested
  by the existing gates.
- **Generating the project with a template engine (cookiecutter, copier)**: a new dependency and a
  second source of truth for files that already exist verbatim in the template.
- **Idempotent re-runs**: re-running on a project the owner has since edited would rewrite
  their changes; refusing is safer and the state is easy to detect.
- **Editing the template files with patterns that delete blocks**: fragile against edits that
  look unrelated. Whole files that the variant owns (`variant.just`, `README.md`) are replaced,
  and the remaining edits match exact text once or fail.
- **A separate CI job for the generated projects**: it would change the required check names
  (ADR 0007), which needs the owner's approval for no gain over a step inside `check`.
- **`build-mode: autobuild` or a manual build for C#**: better accuracy, but it needs the SDK on
  the CodeQL job and a build that matches `check`; `none` is the documented default for C#.

## Consequences

- In place, `origin/main` is still the template, so the bootstrap commit shows the moved and
  removed tests as deleted (the checker ignores renames). The pull request that bootstraps the
  project needs a `Test changes` justification, which the script's next steps and the README
  say; a project created with `--target` starts a fresh history and does not.

- The template's `check` now generates and checks two projects, about two to three extra
  minutes, and needs the .NET SDK, as it already did for `variant-dotnet`.
- The `codeql (csharp)` job is verified against the documentation and by the generated
  workflow tests, but it never runs in the template; the first generated .NET project is
  where it first runs. Branch protection that requires a check no run has reported under that
  exact name blocks every pull request, so the owner of a .NET project opens the first pull
  request, confirms that `codeql (csharp)` appears under that name, and only then runs
  `setup-repo`; the README and the bootstrap output state this order.
- The generated project keeps the template's name for the .NET solution and namespaces (`App`)
  and for the Python package (`app`); renaming them is the owner's first change in the new
  project.
- A template change that touches the bootstrap anchors must update `scripts/bootstrap.py` in
  the same pull request; the bootstrap tests fail otherwise.
