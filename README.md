# agentic-repo-template

A GitHub template repository that starts personal projects with verified commit conventions,
enforced code style, proportional engineering standards, quality gates, and guardrails for
development with AI coding agents.

## Status

| Milestone | Scope | State |
|---|---|---|
| T0 | Base repository, Python variant, `justfile`, pre-commit, commit message and emoji checks | Done |
| T1 | Agent guardrails: Claude Code settings and hooks, protected tests, PR template | Done |
| T2 | GitHub Actions CI, CodeQL, Dependabot, gitleaks, diff coverage, repository setup script, guardrail gap fixes | Done |
| T3 | .NET variant and equivalent gates, bootstrap script, formatter hook | Done |
| T4 | Azure Pipelines, CI mapping, OIDC deploy module | Planned |
| T5 | Engineering levels, architecture rules, comment heuristics, optional modules, v0.1.0 | Planned |

T3 acceptance, from pull requests #10 and #11 and the CI run of `main` after #11 was merged
(run 48660542559 on `ubuntu-24.04`):

- **.NET example project**: `variant-dotnet` passes inside `check` on Windows and Linux, with a
  locked restore, 23 xUnit tests including the NetArchTest rules, and no vulnerable packages.
- **Both variants generated and checked**: `tests/test_bootstrap_generated.py` bootstraps each
  variant into an empty directory, starts a git repository, and runs the generated
  `uv run just check`. Both passed on Windows and in CI (`2 passed` in 70 seconds on Linux). An
  in-place bootstrap of the Python variant in a clone passed its `check` once the pull request
  description justified the moved tests.
- **Formatter hook**: fresh headless Claude Code 2.1.341 sessions in a generated Python project
  and a generated .NET project wrote an unformatted file with the `Write` tool, and the
  PostToolUse hook formatted both (ADR 0012).
- **Required checks match**: `tests/test_bootstrap.py` asserts that the generated
  `REQUIRED_CHECKS` equal the generated job names: the six template checks for Python, plus
  `codeql (csharp)` for .NET. The protection of this repository's `main` requires exactly the
  six job names of the template's workflows.

## What is enforced today

- **Commit messages** (`scripts/check_commit_msg.py`): Conventional Commits with the types
  `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `ci`, `build`, `perf`; strict ASCII;
  header up to 72 characters with a lowercase description and no trailing period; body lines up
  to 100 characters; no `Co-Authored-By`, "Generated with", or other attribution trailers. Runs
  as a `commit-msg` hook, over a revision range, or on a pull request title.
  The hook ignores `#` comment lines and the scissors section because git may strip them after
  the hook runs; range mode (`uv run just commits`, part of `check`) validates the stored
  message verbatim, so nothing hidden there reaches a pull request unnoticed.
- **No emojis** (`scripts/check_no_emoji.py`): every tracked text file is scanned. Files that
  must contain emoji are listed in `[tool.check-no-emoji]` in `pyproject.toml`.
- **Code style**: `ruff` format and lint (including commented-out code, `print`, TODO format,
  and public-API docstrings), `mypy --strict`, and `codespell`.
- **.NET variant** (`variants/dotnet/`, ADR 0009): `dotnet format`, a build where analyzer
  warnings are errors (nullable, recommended analyzers, code style, public API docs), xUnit tests
  with NetArchTest architecture rules, NuGet audit and a vulnerable package check, locked package
  versions restored with `--locked-mode`, and coverlet coverage of the changed lines
  (informational). Runs in `check`.
- **Branch names** (`scripts/check_branch_name.py`): `type/short-kebab-description` with the
  commit types; part of `check` on feature branches.
- **Protected tests** (`scripts/check_test_changes.py`): existing test files modified or deleted
  since `origin/main` fail `check` unless the pull request body file passed to it has a real
  `Test changes` justification (`uv run just check <body-file>`), locally and in CI. NuGet lock
  files are exempt, and package versions live in `Directory.Packages.props`, so dependency
  updates never touch a protected file (ADR 0011).
- **Pull request descriptions** (`scripts/check_pr_body.py`, `.github/pull_request_template.md`):
  required sections, no emoji or attribution, and a Squash message of at most 5 ASCII lines.
- **Agent guardrails** (`.claude/`): Claude Code attribution is off; deny rules block pushes to
  `main`, force pushes, `--no-verify`, tags, releases, and owner-only `gh` commands for both the
  Bash and the PowerShell tool; a PreToolUse hook validates every `git commit`, `git push`, and
  `gh pr create` before it runs; a PostToolUse hook formats each Python or C# file that an edit
  changed and never blocks (ADR 0012). See [docs/AGENT_WORKFLOW.md](docs/AGENT_WORKFLOW.md).
- **Guardrail configuration** (ADR 0004): edits to the Claude Code settings, the hooks, `.git/`,
  and `scripts/check_*.py` prompt in every interactive mode; a ConfigChange hook keeps project and
  local settings from reloading mid-session (restart to apply a change); `.env` files other than
  `.env.example` are denied to the file tools; Claude Code 2.1.295 or later is required
  (`uv run just doctor`). See [docs/SECURITY.md](docs/SECURITY.md) for what these do not cover.
- **CI** (`.github/workflows/ci.yml`, ADR 0006): on every pull request, the checkers from the
  base branch validate the title, description, branch name, commit messages, emoji, and test
  changes, so a pull request cannot weaken them to pass; the full `uv run just check` runs on the
  pull request, with diff coverage reported (informational); gitleaks scans the full history;
  actionlint, from the release binary pinned by checksum, lints the workflows (ADR 0008).
  CodeQL scans Python and the workflows; Dependabot updates uv, Actions, and the .NET variant's
  NuGet packages weekly.
- **Bootstrap** (`scripts/bootstrap.py`, ADR 0010): turns the template into a Python or .NET
  project and refuses a second run; the template's `check` generates both variants into empty
  directories and runs their own `check`.
- **Protected `main`** (`uv run just setup-repo`, owner only, ADR 0007): the six CI checks are
  required, so a red pull request cannot be merged, by the owner either; squash-only merges,
  linear history, no force push or deletion; Dependabot alerts, secret scanning, and push
  protection are enabled. Pull requests #6 and #7 show a blocked pull request and a weakened
  checker that still fails.

Examples of rejected commits (output captured from the hook):

```text
$ git commit -m "feat: add runner" -m "Co-Authored-By: Someone <someone@example.com>"
commit message conventions...............................................Failed
commit message: line 3: attribution trailers and tool credits are not allowed

$ git commit -m "feature: add runner"
commit message conventions...............................................Failed
commit message: unknown type 'feature'; allowed: feat, fix, refactor, test, docs, chore, ci, build, perf
```

The same commit attempted by an agent never reaches git (output captured from Claude Code):

```text
PreToolUse:Bash hook error: [uv run ... .claude/hooks/pre_tool_use.py]: Blocked by the
repository guardrails (.claude/hooks/pre_tool_use.py):
- git commit: commit message: line 3: attribution trailers and tool credits are not allowed
See CLAUDE.md, section 'Guardrails', for how to proceed.
```

## Style conventions

Commit descriptions use the imperative mood ("add runner", not "added runner"). The script only
rejects a denylist of common non-imperative first words, such as "added" or "fixes", so the rest
of this convention is left to review.

## Getting started

Prerequisites: [uv](https://docs.astral.sh/uv/) and, for the .NET variant's gates in `check`, the
.NET 10 SDK (`global.json` selects the 10.0.400 feature band or a later patch). Everything else,
including `just`, is pinned in `uv.lock`.

```text
uv sync                 # create the environment with the pinned tools
uv run just setup       # install the pre-commit and commit-msg git hooks
uv run just check       # run every blocking gate
uv run just doctor      # verify the Claude Code version the guardrails need
uv run just setup-repo --dry-run  # owner: show the repository settings and protection to apply
uv run just             # list all recipes
```

## Creating a project from this template

1. Use GitHub's "Use this template" button and clone the new repository.
2. On the clean working tree, run `uv run just bootstrap python` or
   `uv run just bootstrap dotnet`. It moves the variant to the root, removes the other variant
   and the template-only parts, and refuses to run twice. `--target <empty directory>` writes a
   copy instead, and `--name` sets the project name (default: the directory name).
3. Commit on a branch and open a pull request. The bootstrap moved the variant's tests and
   removed the template's own, so the description's `Test changes` section must say so; pass
   the description file to `uv run just check <file>`. Then the owner runs
   `uv run just setup-repo`.

A .NET project requires a seventh check, `codeql (csharp)`, which no run has reported yet when
the project is created. A required check that never reports under that exact name blocks every
pull request, so follow this order: open the first pull request, confirm that a check named
exactly `codeql (csharp)` appears on it, and only then run `uv run just setup-repo`. The
bootstrap prints the same steps.

A generated project keeps the guardrail scripts, the hooks, their tests, and the template's
ADRs; its README lists them as inherited, and its own ADRs continue the numbering (ADR 0010).
Creating a project in three steps is the acceptance criterion of T5.

## Repository layout

```text
scripts/            gate scripts (standard library only)
.claude/            Claude Code settings, hooks, and path-scoped rules
.github/            CI and CodeQL workflows, Dependabot, CODEOWNERS, pull request template
tests/              tests for the scripts and the hooks, including real commits and bootstrap
variant.just        template recipes; bootstrap replaces it with the variant's gate list
variants/python/    skeleton and configuration for generated Python projects
variants/dotnet/    skeleton and configuration for generated .NET projects
docs/adr/           architecture decision records
docs/AGENT_WORKFLOW.md  sessions, models, and guardrail layers
docs/SECURITY.md    security model and limits of the local guardrails
```

## Documentation

- [Agent rules](CLAUDE.md)
- [Agent workflow](docs/AGENT_WORKFLOW.md)
- [ADR 0001: task logic in a justfile and Python scripts](docs/adr/0001-task-logic-in-just-and-python-scripts.md)
- [ADR 0002: one parsing PreToolUse hook for git and gh](docs/adr/0002-claude-code-hook-design.md)
- [ADR 0003: existing tests change only with a justification](docs/adr/0003-tests-as-contract.md)
- [ADR 0004: protect the guardrail configuration during a session](docs/adr/0004-protect-guardrail-configuration.md)
- [ADR 0005: enforce `just check` in CI, not with a Stop hook](docs/adr/0005-no-stop-hook-for-check.md)
- [ADR 0006: CI judges pull requests with the base branch's checkers](docs/adr/0006-ci-trusts-base-branch-checkers.md)
- [ADR 0007: owner-run, idempotent repository setup script](docs/adr/0007-repository-setup-script.md)
- [ADR 0008: actionlint from the release binary, pinned by checksum](docs/adr/0008-actionlint-from-the-release-binary.md)
- [ADR 0009: .NET variant gates](docs/adr/0009-dotnet-variant-gates.md)
- [ADR 0010: bootstrap a project from one variant](docs/adr/0010-bootstrap-a-variant.md)
- [ADR 0011: NuGet updates and protected tests, explicit locked restore](docs/adr/0011-nuget-updates-and-protected-tests.md)
- [ADR 0012: never-blocking formatter hook](docs/adr/0012-formatter-hook.md)
- [Security model](docs/SECURITY.md)

## License

[MIT](LICENSE)
