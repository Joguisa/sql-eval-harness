# ADR 0005: Enforce `just check` in CI and branch protection, not with a Stop hook

- Status: accepted
- Date: 2026-12-09

## Context

Rule 9 in CLAUDE.md says that `uv run just check` must pass before a task is done. Claude Code
can enforce this locally with a `Stop` hook: a hook that exits with code 2 or returns
`"decision": "block"` keeps the agent working and gives it the reason. The hooks reference
documents the costs. The hook runs at the end of every turn, including turns that only answer
a question. It must check `stop_hook_active` to avoid blocking on a condition that never
resolves. After eight consecutive blocks Claude Code overrides the hook and ends the turn
anyway. `onFailure: "block"` has no effect on `Stop` hooks, so a hook that fails to start lets
the turn end.

`just check` takes about three minutes on a development machine and needs the PR body file when
existing tests changed (ADR 0003), which the hook would have no reliable way to find.

## Decision

1. No `Stop` hook in this milestone.
2. Rule 9 is enforced where an agent cannot skip it: the CI workflow runs the same `just check`
   on every pull request with the PR body, and branch protection on `main` requires that check
   to pass before merge.
3. Locally, the git hooks and the PreToolUse hook (ADR 0002) already block commits, pushes, and
   pull requests that break the conventions.
4. An optional, opt-in `Stop` hook is reconsidered in T5, together with the reviewer and
   test-writer subagents, when its cost can be measured on real sessions.

## Alternatives

- **Stop hook that runs `just check` on every turn.** Adds minutes to every answer,
  loops on failures the agent cannot fix, and gives up after eight blocks.
- **Stop hook that runs only when files changed.** Cheaper, but still blind to the PR body and
  still capped; it would duplicate CI without being a boundary.
- **Prompt-only enforcement.** Rule 9 stays in CLAUDE.md as guidance in any case; it is not
  sufficient alone, which is why CI and branch protection carry the enforcement.

## Consequences

- A local session can end with `check` failing; the pull request then fails CI and cannot be
  merged. The cost is a later feedback loop, not a broken `main`.
- The decision depends on the CI workflow (`.github/workflows/ci.yml`, ADR 0006) and branch
  protection (`scripts/setup_repo.py`, ADR 0007), both active: `check` is a required status
  check, and the protection applies to admins, so a pull request whose `check` fails cannot be
  merged. Pull request #6 demonstrates it.
- Revisit in T5, or earlier if sessions often end with a failing `check`.
