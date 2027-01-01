# sql-eval-harness

A command-line harness (`evalh`) that evaluates language models on text-to-SQL in a reproducible
and comparable way. It measures execution accuracy with confidence intervals, hallucinated
identifiers and correct abstention, and cost, latency, and consistency across repetitions. API
models (Claude) and local models (Ollama) run under the same protocol, and a response cache
reproduces any published report without spending credit.

The project was created from agentic-repo-template (Python variant): commit conventions, code
style, quality gates, and guardrails for AI coding agents are enforced from the first commit.

## Status

| Milestone | Scope | State |
|---|---|---|
| M0 | Repository from the template, engineering levels, `FakeProvider`, logging with secret redaction, `.env.example` | Done |
| M1 | Data models, run store, async runner, response cache, resume, budget and `estimate`, Anthropic provider | In review |
| M2 | SQL sandbox, `text2sql` task, `chinook-v1` suite and its validation, execution scoring | Planned |
| M3 | Aggregation, statistics, plots, HTML, Markdown, and CSV reports | Planned |
| M4 | Ollama provider, Anthropic prompt caching and Batch API, schema variants | Planned |
| M5 | Error taxonomy, LLM-as-judge with calibration | Planned |
| M6 | Full documentation, published fixtures, v0.1.0 | Planned |

Tests and CI never call a model API. Live runs happen only when the owner starts them, with a
key and a spending cap.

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

## Running an experiment

```text
uv run evalh estimate configs/fake-demo.yaml   # expected and maximum cost, checked against the cap
uv run evalh run configs/fake-demo.yaml        # offline run with the deterministic fake provider
uv run evalh run CONFIG --resume RUN_ID        # finish an interrupted or incomplete run
```

`run` estimates first and refuses when the estimate times the safety factor exceeds the spending
cap in the experiment file; a file without a cap is rejected. Live Anthropic runs read the key
from `EVALH_ANTHROPIC_API_KEY` in `.env` (see `.env.example`). Results go to `runs/` and the
response cache to `.evalcache/` (ADR 0020).

## What is enforced

- **Code**: `ruff` format and lint, `mypy --strict`, `pytest` with `hypothesis`, `codespell`,
  and coverage of the changed lines (informational).
- **Commits, branches, and pull requests**: Conventional Commits in ASCII without attribution,
  `type/short-kebab-description` branches, and the pull request template. A pull request title is
  limited to 64 characters to leave room for the squash suffix ` (#N)` (ADR 0031). Of the commit
  and title rules, Dependabot is exempt only from length limits: the body line width, the header
  limit of its branch commits, and the title limit in CI (ADR 0032). CI also skips its branch
  name and description (ADR 0006). See [CLAUDE.md](CLAUDE.md).
- **Protected tests**: existing tests change only with a `Test changes` justification.
- **Agent guardrails**: Claude Code settings and hooks block pushes to `main`, force pushes,
  `--no-verify`, and malformed commits or pull requests; a PostToolUse hook formats edited
  files. See [docs/AGENT_WORKFLOW.md](docs/AGENT_WORKFLOW.md).
- **CI**: `pr-gates`, `check`, `gitleaks`, `actionlint`, and CodeQL for Python and the
  workflows; Dependabot updates uv and Actions weekly.

## Repository layout

```text
src/evalh/          the evalh package: models, providers, runner, pricing, CLI
configs/            experiment files (the live smoke test and an offline demo)
suites/             evaluation suites (the synthetic smoke suite for now)
pricing.yaml        model prices with date and source, read by estimate and the budget
tests/              tests of the application, the gate scripts, and the hooks
scripts/            gate scripts (standard library only)
.claude/            Claude Code settings, hooks, and path-scoped rules
.github/            CI and CodeQL workflows, Dependabot, CODEOWNERS, pull request template
docs/adr/           architecture decision records
docs/AGENT_WORKFLOW.md  sessions, models, and guardrail layers
docs/SECURITY.md    security model and limits of the local guardrails
docs/ENGINEERING.md engineering levels per practice
docs/architecture.md  layers and allowed dependencies
```

## Documentation

- [Agent rules](CLAUDE.md)
- [Agent workflow](docs/AGENT_WORKFLOW.md)
- [Security model](docs/SECURITY.md)
- [Engineering levels](docs/ENGINEERING.md)
- [Architecture](docs/architecture.md)

Architecture decisions inherited from agentic-repo-template:

- [ADR 0001: Task logic lives in a justfile and Python scripts, not in CI YAML](docs/adr/0001-task-logic-in-just-and-python-scripts.md)
- [ADR 0002: Guard agent git and gh calls with one parsing PreToolUse hook](docs/adr/0002-claude-code-hook-design.md)
- [ADR 0003: Existing tests are a contract that changes only with a written justification](docs/adr/0003-tests-as-contract.md)
- [ADR 0004: Protect the guardrail configuration during a session](docs/adr/0004-protect-guardrail-configuration.md)
- [ADR 0005: Enforce `just check` in CI and branch protection, not with a Stop hook](docs/adr/0005-no-stop-hook-for-check.md)
- [ADR 0006: CI judges pull requests with the checkers of the base branch](docs/adr/0006-ci-trusts-base-branch-checkers.md)
- [ADR 0007: Configure the repository and protect main with an owner-run, idempotent script](docs/adr/0007-repository-setup-script.md)
- [ADR 0008: Lint workflows with the official actionlint binary, pinned by checksum](docs/adr/0008-actionlint-from-the-release-binary.md)
- [ADR 0009: Gate the .NET variant with SDK analyzers, xUnit, NetArchTest, and coverlet](docs/adr/0009-dotnet-variant-gates.md)
- [ADR 0010: Bootstrap a project by keeping one variant and removing the template parts](docs/adr/0010-bootstrap-a-variant.md)
- [ADR 0011: NuGet updates leave protected tests alone, and restore is locked explicitly](docs/adr/0011-nuget-updates-and-protected-tests.md)
- [ADR 0012: Format edited files in a PostToolUse hook that never blocks](docs/adr/0012-formatter-hook.md)

This project's own decisions (new ones copy [docs/adr/0000-template.md](docs/adr/0000-template.md)):

- [ADR 0013: One async provider protocol with typed errors and a deterministic fake](docs/adr/0013-provider-interface.md)
- [ADR 0014: JSON logs redacted by a filter on the handler the harness installs](docs/adr/0014-logging-with-secret-redaction.md)
- [ADR 0015: Trials keyed by a content hash, stored once per run as soon as they end](docs/adr/0015-trial-identity-and-run-store.md)
- [ADR 0016: A content-addressed response cache with four modes, keyed per repetition](docs/adr/0016-response-cache-and-modes.md)
- [ADR 0017: Bounded concurrency per provider, retries in the runner by error class](docs/adr/0017-runner-concurrency-and-retries.md)
- [ADR 0018: Costs from a dated pricing file, estimated before the run, capped during it](docs/adr/0018-cost-estimate-and-budget.md)
- [ADR 0019: The Anthropic adapter on the official SDK, with an explicit key and no SDK retries](docs/adr/0019-anthropic-provider.md)
- [ADR 0020: An installable package with an `evalh` command that estimates before it spends](docs/adr/0020-installable-package-and-cli.md)
- [ADR 0021: Check the layer rules with import-linter](docs/adr/0021-import-linter-for-layer-rules.md)
- [ADR 0022: Own the run store and response cache contracts in the application layer](docs/adr/0022-ports-for-the-run-store-and-the-response-cache.md)
- [ADR 0023: Check the squash commit message after it lands on main](docs/adr/0023-check-the-squash-commit-message-on-main.md)
- [ADR 0031: Pull request titles leave room for the squash suffix](docs/adr/0031-pull-request-title-leaves-room-for-the-squash-suffix.md)
- [ADR 0032: Dependabot commits skip the length rules](docs/adr/0032-dependabot-commits-skip-the-body-width-rule.md)

## License

[MIT](LICENSE)
