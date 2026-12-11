# {project_name}

A Python project created from agentic-repo-template. Commit conventions, code style, quality
gates, and guardrails for AI coding agents are enforced from the first commit.

## Getting started

Prerequisites: [uv](https://docs.astral.sh/uv/). Everything else, including `just`, is pinned in
`uv.lock`.

```text
uv sync                 # create the environment with the pinned tools
uv run just setup       # install the pre-commit and commit-msg git hooks
uv run just check       # run every blocking gate
uv run just doctor      # verify the Claude Code version the guardrails need
uv run just setup-repo --dry-run  # owner: show the repository settings and protection to apply
uv run just             # list all recipes
```

Run `uv run just setup-repo` once with the owner's credential after the first push: it protects
`main` and requires the six CI checks (ADR 0007).

## What is enforced

- **Code**: `ruff` format and lint, `mypy --strict`, `pytest` with `hypothesis`, `codespell`,
  and coverage of the changed lines (informational).
- **Commits, branches, and pull requests**: Conventional Commits in ASCII without attribution,
  `type/short-kebab-description` branches, and the pull request template; see
  [CLAUDE.md](CLAUDE.md).
- **Protected tests**: existing tests change only with a `Test changes` justification.
- **Agent guardrails**: Claude Code settings and hooks block pushes to `main`, force pushes,
  `--no-verify`, and malformed commits or pull requests; a PostToolUse hook formats edited
  files. See [docs/AGENT_WORKFLOW.md](docs/AGENT_WORKFLOW.md).
- **CI**: `pr-gates`, `check`, `gitleaks`, `actionlint`, and CodeQL for Python and the
  workflows; Dependabot updates uv and Actions weekly.

## Repository layout

```text
src/app/            application code
tests/              tests of the application, the gate scripts, and the hooks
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
