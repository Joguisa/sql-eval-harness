# Agent workflow

How work on this repository is split across sessions and models, and how the guardrails for
agents are layered. The rules for agents are in [CLAUDE.md](../CLAUDE.md).

## Sessions

- One milestone per session. A session does not start work that belongs to the next milestone.
- Each session ends with an open pull request; the owner reviews and merges it.
- Each session leaves the documentation current: the milestone table in the README, this file,
  and any ADR the session required. The next session, possibly on a different model, starts
  from the repository alone.

## Guardrail layers

Each layer assumes the previous one can be bypassed. See ADR 0002 for the hook design,
ADR 0003 for protected tests, ADR 0004 for the protection of the guardrail configuration, and
ADR 0005 for why `just check` is enforced in CI rather than by a Stop hook. The security model
is in [SECURITY.md](SECURITY.md).

## Requirements

- Claude Code 2.1.295 or later. Older versions ignore `onFailure: "block"`, so a hook that fails
  to start lets the call through. `uv run just doctor` checks the installed version and fails
  when Claude Code is missing; `uv run just check` runs the same check and skips it when Claude
  Code is not installed, as in CI.

| Layer | What it enforces | Blocks | Since |
|---|---|---|---|
| `CLAUDE.md` | Rules and how to work with the guardrails | No (guidance) | T0 |
| `.claude/settings.json`, permissions | Deny rules for pushes to `main`, force pushes, `--no-verify`, tags, releases, merges, PR edits, repository changes, `gh api` writes; bypass mode disabled | Yes | T1 |
| `.claude/settings.json`, guardrail files | Ask rules for edits to the settings files, `.claude/hooks/**`, `.git/**`, and `scripts/check_*.py`; `disableAllHooks` set to `false` | Prompts | T2 |
| `.claude/settings.json`, secrets | Read deny rules for `.env` and `.env.*` at any depth, except `.env.example` | Yes | T2 |
| `.claude/hooks/config_change.py` | Project and local settings are not reloaded during a session | Yes | T2 |
| `.claude/rules/` | Path-scoped guidance for `.github/workflows/**`, Python files, and .NET files | No (guidance) | T2, T3 |
| `.claude/settings.json`, attribution | No commit trailer, PR text, or session link added by Claude Code | Yes | T1 |
| `.claude/hooks/pre_tool_use.py` | Commit message, branch name, emoji in files, push targets, PR title and body, test changes justification, owner-only `gh` commands | Yes | T1 |
| `.claude/hooks/post_tool_use.py` | Formats each file an `Edit` or `Write` call changed: `ruff format` for Python, `dotnet format whitespace` for C# (ADR 0012) | No (never blocks) | T3 |
| Git hooks (`uv run just setup`) | Formatting, lint, spelling, emoji, commit message | Yes | T0 |
| `uv run just check` | Every gate, including branch name and test changes over `origin/main..HEAD` | Yes | T0, T1 |
| CI, `pr-gates` job | PR title and body, branch name, commit messages, emoji, test changes, all checked by the base branch's checkers (ADR 0006) | Yes (red check) | T2 |
| CI, `check` job | The pull request's own `uv run just check` with its body, including diff coverage (informational) and the .NET gates (ADR 0009); in the template, both variants are also bootstrapped into empty directories and their own `check` runs (ADR 0010) | Yes (red check) | T2, T3 |
| CI, `gitleaks` job and pre-commit hook | Secrets in every commit of every branch, and in staged changes | Yes | T2 |
| CI, `actionlint` job | Workflow syntax, expressions, and `run:` scripts (with shellcheck), using a release binary pinned by checksum (ADR 0008) | Yes | T2 follow-up |
| CodeQL, Dependabot | Code scanning (public repositories only) and weekly dependency updates for uv, Actions, and NuGet in .NET code (ADR 0011) | Alerts | T2, T3 |
| Branch protection (`uv run just setup-repo`, owner only) | Required checks `pr-gates`, `check`, `gitleaks`, `actionlint`, `codeql (python)`, `codeql (actions)`; up-to-date branches, linear history, no force push or deletion, admins included (ADR 0007) | Yes | T2 |
| Fine-grained agent token | The agent cannot change settings or protection, and the owner reviews as a distinct identity | Planned | T5 |

### Tested behavior

Verified with Claude Code 2.1.340 on Windows 11 (Windows PowerShell 5.1 and Git Bash 5.3):

- Project settings, including hooks and permissions, are reloaded while a session runs. Since
  T2 the ConfigChange hook blocks those reloads (2.1.341: a deny rule copied into
  `.claude/settings.json` mid-session took effect without the hook and was ignored with it).
- `Read(.env)` and `Read(.env.*)` followed by `Read(!.env.example)` in one deny list block `.env`,
  `.env.local`, and `sub/.env.prod`, and leave `.env.example` and `sub/.env.example` readable
  (2.1.341).
- A path-based ask rule such as `Edit(/guard.txt)` is honored in `auto` and `acceptEdits` mode:
  in a headless run, which cannot prompt, the write was denied while an unguarded write
  succeeded (2.1.341).
- The hook runs in exec form (`command` plus `args`, no shell). `${CLAUDE_PROJECT_DIR}` is
  substituted inside `args`, and `uv` resolves to `uv.exe`.
- PreToolUse hooks run before permission rules: a command that both rules and hook reject is
  reported by the hook.
- With `onFailure: "block"`, a missing launcher blocks the call instead of letting it through.
- Deny rules are applied per tool. Each rule exists as `Bash(...)` and `PowerShell(...)`; a
  scoped Bash rule alone would silently disable the PowerShell tool.
- In headless runs (`claude -p --output-format stream-json`), denials appear as
  `permission_denied` events and in `permission_denials` of the result.
- A fresh headless session (2.1.341) in a generated Python project and in a generated .NET
  project wrote an unformatted file with the `Write` tool; the PostToolUse hook formatted it,
  and Claude Code told the agent that a hook had changed the file.
- Hook latency: about 0.5 s for a guarded `git commit` (it scans the repository for emoji), and
  0.1 to 0.2 s for unrelated commands.

### Known gaps

Permission rules match command text, and the hook parses command lines; neither is a security
boundary. Not covered locally:

- Commands hidden in script files, interpreters (`python -c`), `Start-Process`, or `find -exec`.
- Git configuration changed without a git command. Edits to `.git/**` through the built-in file
  tools prompt (ADR 0004), and the hook blocks any git call that mentions `core.hooksPath` and
  expands aliases from the configuration, but shell writes such as `sed -i`, redirection, or
  `Set-Content` are not matched by `Edit` rules.
- The same applies to the other guarded paths: the ask rules see only the built-in file tools.
  The hook scripts and `scripts/check_*.py` run fresh on every call, so a shell edit to them
  takes effect at once; the ConfigChange hook protects only the settings files.
- `"disableAllHooks": false` in project settings can be overridden by `.claude/settings.local.json`
  or a `--settings` file or JSON string, which take precedence over project settings. The
  ConfigChange hook keeps such a change out of a running session, but the next session reads it.
  Only managed settings can prevent this.
- The ConfigChange block is silent: the changed file stays on disk and nothing is shown to the
  owner or the agent. Restart Claude Code to apply any settings change (ADR 0004).
- `.env` deny rules cover the built-in file tools and the Bash file commands Claude Code
  recognizes, such as `cat`. The PowerShell tool (`Get-Content`), interpreters, and scripts can
  still read the files.
- MCP tools (`mcp__<server>__<tool>`) bypass both the PreToolUse hook, which matches only `Bash`
  and `PowerShell`, and the deny rules, which name only those tools. A GitHub MCP server can push,
  merge, or change settings unseen. The mitigation is a fine-grained token on the server side
  (see [SECURITY.md](SECURITY.md)).
- Repository-dependent checks (branch, emoji scan) are skipped when the target directory is not
  yet a repository at the time of the call.
- Edits made in the GitHub web interface.
- Files changed through a shell command are not formatted by the PostToolUse hook, and in C# it
  fixes whitespace only; the format gates in `check` catch the rest (ADR 0012).

CI runs the checkers from the base branch, so a pull request cannot weaken them to pass, but it
can edit the workflow file itself; that is a manual-review boundary (ADR 0006). Branch
protection (ADR 0007) makes a red check block the merge; recovery from a broken required check
is described in [SECURITY.md](SECURITY.md).

## Model selection

Change models by type of task, not in the middle of a task. Switching models inside a session
usually discards the context cache, so switch at milestone boundaries.

| Moment | Model |
|---|---|
| Plan mode and design decisions | Opus, high effort, with Fable as advisor |
| T1: hooks and guardrails (security critical) | Opus, high effort |
| T2: workflow permissions and repository setup script | Opus, high effort to design; Sonnet to implement |
| Scaffolding, scripts, tests, README | Sonnet, medium effort |
| Mechanical tasks (formatting, repetitive text) | Haiku, in subagents |
| Pull request review | A model different from the author (Opus writes, Sonnet or Fable reviews) |

Notes:

- A `reviewer` subagent that pins its own model is planned but not part of T1. When it is
  added, the field name for the model is verified against the Claude Code documentation of the
  installed version.
- Some models may apply additional safeguards to security tasks. If a model declines work on
  guardrails or CI permissions, switch to Opus. Test a model on such a task before relying on it.

## Milestone log

| Milestone | Pull request | Notes |
|---|---|---|
| T0 | feat/t0-foundation | `just` replaces `make` (ADR 0001); gitleaks deferred to T2 |
| T1 | feat/t1-agent-guardrails | Claude Code settings and hook (ADR 0002); protected tests (ADR 0003); CI enforcement of test changes arrives in T2 |
| T2 (part) | feat/t2-guardrail-gaps | Guardrail gap review: ask rules, ConfigChange hook, `.env` read rules, minimum version (ADR 0004); no Stop hook (ADR 0005); PostToolUse formatter and per-variant rules deferred to T3; reviewer and test-writer subagents to T5 |
| T2 | #4 feat/t2-ci-pipeline, #5 feat/t2-repo-protection | CI with base-branch checkers, gitleaks, CodeQL, Dependabot, diff coverage (ADR 0006); `setup_repo.py` in Python per ADR 0001 (ADR 0007); repository made public by the owner for free branch protection and code scanning |
| T2 acceptance | #6, #7 (closed, not merged) | #6: a failing test made the merge state BLOCKED, the fix made it CLEAN. #7: a weakened `check_commit_msg.py` passed both local hooks, and `pr-gates` failed with the base branch's checker. `setup-repo` dry run, real run, and a second dry run with no changes; gitleaks over all 45 commits of all refs, no leaks. actionlint in CI with a pinned binary follows after T2 |
| T3 (part 1) | feat/t3-dotnet-variant | .NET variant and gates (ADR 0009): `net10.0` on the preinstalled SDK, analyzers as errors, xUnit v3 on VSTest, NetArchTest.Rules proven on `net10.0`, vulnerable package check that parses JSON because the listing exits 0, coverlet diff coverage; per-variant rules files. Bootstrap, variant generation tests, and the PostToolUse formatter hook follow in part 2 |
| T3 (part 2) | feat/t3-bootstrap | `scripts/bootstrap.py` keeps one variant and refuses a second run; generated .NET projects require `codeql (csharp)` with `build-mode: none` (verified against the documentation, not yet run) (ADR 0010); both variants bootstrapped into empty directories pass their own `check` inside the template's `check`; lock files exempt from protected tests, explicit `--locked-mode`, Dependabot for NuGet (ADR 0011); never-blocking PostToolUse formatter proven in fresh headless sessions (ADR 0012) |
| T3 acceptance | #10, #11, docs/t3-acceptance | Evidence in the README status section: both variants generated into empty directories pass their `check` on Windows and in the `main` CI run after #11; formatter hook proven in headless sessions; generated required checks equal the job names, and `main` requires the template's six. Generated .NET projects run `setup-repo` only after the first pull request shows `codeql (csharp)` |
