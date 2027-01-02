# Security model for AI coding agents

This repository is worked on by AI coding agents. This document states what the local
guardrails protect, what they do not, and which controls carry the weight. The layers are listed
in [AGENT_WORKFLOW.md](AGENT_WORKFLOW.md); the rules for agents are in [CLAUDE.md](../CLAUDE.md).

## Trust boundary

The local layers (permission rules, Claude Code hooks, git hooks) guide a cooperative agent and
catch mistakes. They are not a security boundary: they match command text and file paths, and
an agent with a shell can reach the same effect in ways they do not recognize. The boundary is
on the server side.

Active:

- CI on every pull request (`.github/workflows/ci.yml`). The `pr-gates` job runs the checkers
  from the base branch against the pull request as data, so weakening a checker in the same pull
  request does not help (ADR 0006). The `check` job runs `uv run just check` (ADR 0005). The
  `gitleaks` job scans every commit of every branch with a configuration the pull request
  cannot change. Dependabot pull requests skip only the branch name check, the description
  check, and the title length, keyed on the pull request author `dependabot[bot]` (ADR 0006).
  The commit message check also skips the body line width, and the header length of headers
  without ` (#N)`, for commits whose author address is the Dependabot noreply address. That
  address is forgeable; the rules are cosmetic, and squash merge discards those commits, so the
  risk is accepted (ADR 0032).

Applied by the owner with `uv run just setup-repo` (ADR 0007), after a `--dry-run`, and active
since 2026-12-10:

- Branch protection on `main`: the CI checks in `REQUIRED_CHECKS` (six; seven with
  `codeql (csharp)` in a .NET project) are required and bound to the GitHub Actions
  app, branches must be up to date, history is linear, force pushes and deletion are blocked,
  and the rules apply to admins too. GitHub offers branch protection for private repositories
  of personal accounts only on paid plans; this repository is public.
- Squash-only merges, Dependabot alerts and security updates, secret scanning, and push
  protection.
- Optional code owner review (`.github/CODEOWNERS`) for `.github/`, `.claude/`, `scripts/`, and
  the build configuration, with `--require-code-owner-review`.

Planned:

- A fine-grained personal access token for the agent, limited to this repository and to the
  permissions it needs (contents and pull requests, read and write), so that it cannot change
  repository settings or branch protection and so that the owner reviews as a distinct identity.
  Until then the agent uses the owner's `gh` credential, so code owner review cannot be required
  and review of every change to `.github/` stays a manual step.

## Recovering from a broken required check

`scripts/setup_repo.py` protects `main` with `enforce_admins` on (ADR 0007), so the owner cannot
merge around a required check either. A required check can break in two ways: it never reports
(a job or CodeQL language was renamed or removed, or the workflow file is invalid), and the pull
request waits forever on "Expected"; or it fails for reasons outside the pull request (a GitHub
outage, a broken upstream action). Only the owner recovers, with the owner's credential, never
through the agent. In order of preference:

1. **Flaky failure.** Re-run the failed jobs: `gh run rerun <run-id> --failed`.
2. **Renamed or removed check.** Change the job names and `REQUIRED_CHECKS` in
   `scripts/setup_repo.py` in the same pull request; `tests/test_setup_repo.py` fails if they
   disagree. Before merging it, check out that branch and run
   `uv run just setup-repo --dry-run`, then `uv run just setup-repo`. The protection then
   requires the new names, which the pull request reports, and it can be merged.
3. **Broken workflow on `main` or a CI outage.** Lift the admin enforcement, merge the fix, and
   restore it:

   ```text
   gh api --method DELETE repos/<owner>/<repo>/branches/main/protection/enforce_admins
   (merge the fix, stating in the pull request why the checks were bypassed)
   uv run just setup-repo --dry-run
   uv run just setup-repo
   ```

   The same can be done in Settings > Branches by clearing "Do not allow bypassing the above
   settings".

After any recovery, `uv run just setup-repo --dry-run` on `main` must report no changes; that is
the proof that the protection is back to its declared state.

## CI workflow changes

With the `pull_request` trigger, GitHub runs the workflow file from the pull request. A pull
request that edits `.github/workflows/` can disable any job, and no check can prevent that from
inside the same workflow; `pull_request_target` would, but it runs with write access and is
forbidden here. Review every change to `.github/` before merging. Code owner review makes that
review mandatory once the agent has its own identity.

## Code scanning and secret scanning

CodeQL (`.github/workflows/codeql.yml`), GitHub secret scanning, and push protection are free
for public repositories. For a private repository of a personal account they need paid GitHub
Code Security and Secret Protection licenses, which are not available on the Free or Pro plans;
the CodeQL job is skipped while the repository is private, and the `gitleaks` job is the only
secret scan.

## MCP tools

MCP servers expose tools named `mcp__<server>__<tool>`. They are outside the local guardrails:

- The PreToolUse hook matches only the `Bash` and `PowerShell` tools. A GitHub MCP server can
  create commits, push files, merge pull requests, or edit repository settings without the hook
  seeing the call.
- The deny rules in `.claude/settings.json` name `Bash(...)` and `PowerShell(...)` commands.
  They do not match MCP tools, which are governed only by `mcp__...` rules.

Mitigation: give every MCP server that can write to GitHub (or any other service) a
fine-grained token scoped on the server side to what the agent may do, and keep merge, release,
and administration rights with the owner. Deny rules such as `mcp__github__merge_pull_request`
can be added per project, but they depend on the server's tool names and are not a boundary.

## Secrets

- Never commit credentials. `.env` and `.env.*` are ignored by git; `.env.example` holds
  variable names only.
- `Read` deny rules keep `.env` and `.env.*` (except `.env.example`) out of the built-in file
  tools and the shell commands Claude Code recognizes, such as `cat`. They do not cover the
  PowerShell tool (`Get-Content`), interpreters (`python -c`), or scripts that read the file.
  Keep long-lived secrets out of the working tree where possible.
- API key variables use project-specific names (for example `<PROJECT>_ANTHROPIC_API_KEY`) so
  that Claude Code does not bill against the API by mistake.

## Generated SQL

From M2 on, the harness runs SQL written by the models it evaluates, and treats it as untrusted
input. Three independent layers stand between that text and the suite's database:

1. The validator (ADR 0024) accepts one `SELECT` or set operation, with an optional `WITH`, by
   an allowlist walk over the sqlglot tree, refuses unknown functions, and bounds how much
   SQLite would expand CTE references, which no SQLite callback can interrupt.
2. The sandbox (ADR 0025) runs the query on a private copy, opened read-only and immutable,
   with an authorizer that allows only reads of the database's own tables, row counts of
   CTEs the statement declares, and calls of allowlisted functions. The authorizer is the
   boundary: it holds even if the validator is wrong. Only `evalh.cli` may import the sandbox,
   an import-linter contract; everything else reaches it through the validator.
3. Limits (ADR 0026) cut queries at a deadline, cap the rows, the size of every value and of
   the text, keep temporary storage on files, and cap SQLite's heap for the whole process.

`tests/test_sql_attacks.py` runs every known attack (comment injection, stacked statements,
`ATTACH`, `VACUUM INTO`, `PRAGMA`, extension loading, writes, cartesian products, unbounded
recursion) through both paths and checks that neither the copy nor the source changes and that
no file appears. A query cut by the deadline can still write temporary files until it is cut;
see ADR 0026.

## Reporting a vulnerability

Report suspected vulnerabilities to the repository owner privately, not in a public issue.
