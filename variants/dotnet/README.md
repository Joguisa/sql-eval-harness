# {project_name}

A .NET project created from agentic-repo-template. Commit conventions, code style, quality
gates, and guardrails for AI coding agents are enforced from the first commit.

## Getting started

Prerequisites: the .NET 10 SDK (`global.json` selects the 10.0.400 feature band or a later
patch) and [uv](https://docs.astral.sh/uv/), which runs the guardrail scripts and hooks (ADR
0009). Everything else, including `just`, is pinned in `uv.lock`, `Directory.Packages.props`,
and the `packages.lock.json` files.

```text
uv sync                 # create the environment with the pinned tools
uv run just setup       # install the pre-commit and commit-msg git hooks
uv run just check       # run every blocking gate
uv run just dotnet-lock # regenerate the lock files after a package version change
uv run just doctor      # verify the Claude Code version the guardrails need
uv run just setup-repo --dry-run  # owner: show the repository settings and protection to apply
uv run just             # list all recipes
```

Protect `main` in this order, because a required check that no workflow has reported under that
exact name blocks every pull request (ADR 0007, ADR 0010):

1. Open the first pull request and let its checks run.
2. Confirm that a check named exactly `codeql (csharp)` appears on it.
3. Only then run `uv run just setup-repo` with the owner's credential. It requires the seven CI
   checks: the six of the template and `codeql (csharp)`.

## What is enforced

- **.NET code**: `dotnet format`, a build where analyzer warnings are errors (nullable,
  recommended analyzers, code style, public API docs), xUnit tests with NetArchTest architecture
  rules, NuGet audit and a vulnerable package check, a locked restore, and coverage of the
  changed lines (informational). See ADR 0009 and ADR 0011.
- **Guardrail scripts**: `ruff`, `mypy --strict`, `pytest`, and `codespell` on `scripts/`,
  `.claude/hooks/`, and their tests.
- **Commits, branches, and pull requests**: Conventional Commits in ASCII without attribution,
  `type/short-kebab-description` branches, and the pull request template; see
  [CLAUDE.md](CLAUDE.md).
- **Protected tests**: existing tests, the test project file included, change only with a
  `Test changes` justification; lock files are exempt (ADR 0011).
- **Agent guardrails**: Claude Code settings and hooks block pushes to `main`, force pushes,
  `--no-verify`, and malformed commits or pull requests; a PostToolUse hook formats edited
  files. See [docs/AGENT_WORKFLOW.md](docs/AGENT_WORKFLOW.md).
- **CI**: `pr-gates`, `check`, `gitleaks`, `actionlint`, and CodeQL for C#, Python, and the
  workflows; Dependabot updates NuGet, uv, and Actions weekly.

## Repository layout

```text
src/App/            application code: Domain (pure logic) and Adapters (I/O)
tests/App.Tests/    xUnit tests, including the architecture rules
tests/              tests of the gate scripts and the hooks
scripts/            gate scripts (standard library only)
.claude/            Claude Code settings, hooks, and path-scoped rules
.github/            CI and CodeQL workflows, Dependabot, CODEOWNERS, pull request template
docs/adr/           architecture decision records
docs/AGENT_WORKFLOW.md  sessions, models, and guardrail layers
docs/SECURITY.md    security model and limits of the local guardrails
```

## Documentation

- [Agent rules](CLAUDE.md)
- [Agent workflow](docs/AGENT_WORKFLOW.md)
- [Security model](docs/SECURITY.md)

Architecture decisions inherited from agentic-repo-template:

{inherited_adrs}

This project's own decisions start at ADR {next_adr}; copy
[docs/adr/0000-template.md](docs/adr/0000-template.md).

## License

[MIT](LICENSE)
