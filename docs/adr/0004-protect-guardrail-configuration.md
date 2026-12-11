# ADR 0004: Protect the guardrail configuration during a session

- Status: accepted
- Date: 2026-12-09

## Context

The guardrails of ADR 0002 live in files the agent can edit: `.claude/settings.json`, the
untracked `.claude/settings.local.json`, the hook scripts in `.claude/hooks/`, the checkers in
`scripts/check_*.py`, and the git configuration in `.git/`. Claude Code watches the settings
files and reloads them while a session runs. An agent that writes `"disableAllHooks": true` or a
new allow rule to `settings.local.json` changes its own limits at once, and the file never shows
up in a diff.

Facts from the Claude Code documentation (permissions, permission modes, hooks, settings), checked
on 2026-12-09. Items marked "tested" were also confirmed with headless runs of Claude Code
2.1.341:

- A permission path that starts with `/` is anchored at the settings source; in project settings
  that is the primary working directory (tested). `//` is the absolute form. `Edit(...)` rules
  apply to every built-in tool that edits files, including `Write` and `NotebookEdit`. Read
  deny rules also block `Edit` and `Write` on the same paths.
- Rules are evaluated deny, then ask, then allow. An allow rule cannot carve an exception out of
  a deny rule. A deny or ask pattern that starts with `!` carves paths out of the bare or `./`
  rules listed before it in the same file; it cannot reach rules anchored with `/`, `~/`, or `//`.
- `.git/` and `.claude/` are protected paths: writes to them prompt in `default` and
  `acceptEdits` mode, but in `auto` mode they are routed to the classifier. Path-based ask rules
  resolve as a prompt in `auto` mode; in `dontAsk` mode they deny the call. Tested: in headless
  runs, which cannot prompt, an `Edit(/guard.txt)` ask rule denied a `Write` to `guard.txt` in
  both `auto` and `acceptEdits` mode while an unguarded write succeeded.
- `ConfigChange` hooks run when a settings or skill file changes, with matchers `user_settings`,
  `project_settings`, `local_settings`, `policy_settings`, and `skills`. Exit code 2 blocks the
  reload. The blocked change stays on disk and surfaces no message to the user or to Claude; only
  the debug log records it. `policy_settings` changes cannot be blocked.
- `disableAllHooks` follows settings precedence: managed, then `--settings`, then local project,
  then shared project, then user settings.
- `onFailure: "block"` requires Claude Code 2.1.295 or later. The documentation states no version
  for `ConfigChange`, for `!` negation in permission rules, or for `paths:` in `.claude/rules/`,
  and it does not say whether `onFailure` applies to `ConfigChange` hooks.

## Decision

1. Ask rules in `.claude/settings.json` for `Edit(/.claude/settings.json)`,
   `Edit(/.claude/settings.local.json)`, `Edit(/.claude/hooks/**)`, `Edit(/.git/**)`, and
   `Edit(/scripts/check_*.py)`. The rules for `.claude/` and `.git/` repeat the built-in
   protection in `default` and `acceptEdits` mode; they exist so that `auto` mode prompts too
   instead of leaving the decision to the classifier.
2. A `ConfigChange` hook, `.claude/hooks/config_change.py`, matcher
   `project_settings|local_settings`, exits with code 2 so that a session keeps the settings it
   started with. Malformed input is blocked. `onFailure` is `"block"`.
3. `"disableAllHooks": false` is set explicitly in `.claude/settings.json`, so a `true` in user
   settings does not turn the hooks off for this project.
4. Deny rules `Read(.env)` and `Read(.env.*)`, followed by `Read(!.env.example)`, keep secrets
   files out of the built-in file tools at any depth while the template file stays readable.
5. The minimum Claude Code version is 2.1.295. `scripts/check_claude_version.py` checks it in
   `uv run just check` (skipped where Claude Code is not installed, such as CI) and in
   `uv run just doctor` (where it is required).

### Owner friction from the ConfigChange hook

The hook blocks every reload of project and local settings, including edits the owner makes, and
including changes that would tighten the rules. The block is silent: the file on disk changes,
the session ignores it, and nothing is shown. The owner must restart Claude Code to apply any
settings change.

This is accepted. Settings changes are rare, deliberate, and reviewed in a pull request, and a
restart is cheap. A session whose limits cannot change under it is easier to reason about than
one where an edit to an untracked file can widen them. The friction is documented in CLAUDE.md
and in AGENT_WORKFLOW.md, the hook explains the block on stderr for the debug log, and the
decision is revisited if the silent block causes real confusion.

### Deviations from the requested scope

- The `.env.example` exemption is a `!` negation inside the deny list, not an allow rule: an
  allow rule cannot override a deny rule, and `test_claude_settings.py` keeps the allow list
  empty. The patterns are bare rather than anchored with `/`, because a `!` pattern cannot carve
  out of anchored rules. Tested: `.env`, `.env.local`, and `sub/.env.prod` were denied;
  `.env.example` and `sub/.env.example` were read.
- The minimum version covers `onFailure` only. `ConfigChange`, `!` negation, and path-scoped
  rules have no documented minimum; they were tested with 2.1.341. `onFailure` on the
  `ConfigChange` hook is kept for consistency even though its effect there is undocumented.

## Alternatives

- **Deny instead of ask for the guardrail paths.** The owner edits these files through Claude
  Code as well; a prompt keeps that possible while no mode applies the edit silently.
- **No ConfigChange hook, rely on the ask rules.** Ask rules see only the built-in file tools; a
  shell command can still write `settings.local.json`, and the reload would apply it at once.
- **ConfigChange hook that blocks only loosening changes.** Requires diffing settings against
  the previous state on every change; a parser mistake would let the change through. Blocking
  every reload is simple and fails closed.
- **An allow rule for `.env.example`.** Has no effect under deny-first evaluation.

## Consequences

- Edits to the guardrail files prompt in every interactive mode. In `dontAsk` mode they are
  denied, and in headless runs without a prompt they are denied as well.
- Settings changes need a restart, silently. A new session still reads a changed
  `settings.local.json` or a `--settings` file; those can set `disableAllHooks` back to `true`.
  Only managed settings can prevent that.
- Shell writes (`sed -i`, redirection, `Set-Content`, interpreters) to the guarded paths are not
  matched by `Edit` rules. For the settings files the reload block still keeps the change out
  of the running session. The hook scripts and `scripts/check_*.py` are run fresh on every call,
  so a shell edit to them takes effect at once; only review and the server-side layers catch it.
- The file tools can no longer create or edit `.env` or `.env.*` files other than
  `.env.example`; the owner edits them outside Claude Code.
- Read deny rules cover the built-in tools and the Bash file commands Claude Code recognizes,
  such as `cat`. They do not cover the PowerShell tool or interpreters.
- Hook and permission behavior depends on the installed version and is rechecked when Claude Code
  changes.
