# ADR 0002: Guard agent git and gh calls with one parsing PreToolUse hook

- Status: accepted
- Date: 2026-12-09

## Context

Agents run git and gh through the Claude Code Bash tool and, on Windows, the PowerShell tool.
The commit message, branch, push, and pull request rules must hold for those calls even when the
git hooks are not installed or are skipped.

Claude Code offers two mechanisms. Permission rules match the command text with wildcards; the
documentation itself calls argument constraints fragile, since `git -C . push origin main` does
not match `Bash(git push *)`. PreToolUse hooks receive the full command as JSON and can block it
with exit code 2, but a hook that fails to start or times out is a non-blocking error unless
`onFailure` is `"block"`.

## Decision

1. Use both layers. Deny rules cover the plain forms of forbidden commands and keep working if
   the hook breaks. The hook is the precise layer.
2. One hook entry, matcher `Bash|PowerShell`, no `if` filter, so compound commands (`cd x &&
   git commit`), wrappers (`bash -c`, `powershell -Command`, `cmd /c`, `eval`, `iex`, `env`,
   `uv run`), and command substitutions are all seen by the parser.
3. The hook is Python with the standard library, run in exec form as `uv run --frozen --quiet
   --project ${CLAUDE_PROJECT_DIR} python .../pre_tool_use.py`, with `onFailure: "block"`. Exec
   form avoids any dependence on which shell Claude Code would use for a shell-form hook.
4. The hook parses the command line itself (Bash, PowerShell, and cmd quoting, here-documents,
   here-strings, redirections) and resolves git and gh options the way those tools do, including
   git's unambiguous long-option prefixes and short-flag clusters.
5. It fails closed: a value that depends on a shell expansion, a message that would come from an
   editor, an unparsable command that mentions git or gh, or an internal error while checking a
   git or gh call is blocked with a message that says how to proceed. Unrelated commands are
   never blocked.
6. The checks reuse `scripts/check_commit_msg.py`, `check_no_emoji.py`, `check_branch_name.py`,
   `check_pr_body.py`, and `check_test_changes.py`, so the hook, the git hooks, and CI share one
   implementation of each rule.
7. Every deny rule exists for both `Bash` and `PowerShell`; a scoped Bash rule alone turns the
   PowerShell tool off without a warning.
8. `git commit`, `git push`, and `gh pr create` are blocked when the working directory the hook
   tracks cannot be determined or holds no git repository at the time of the call, instead of
   skipping the branch, emoji, tag, or test change checks. The hook tracks directory commands
   (`cd`, `pushd`, `Set-Location`, and their aliases) and `git -C`; other ways of changing
   directory are listed as known gaps in `docs/AGENT_WORKFLOW.md`. On Windows, Git Bash drive
   paths (`/c/repo`) in those commands and in message and body file arguments are read as
   `C:/repo`; other rooted paths such as `/tmp` depend on the MSYS mount table and count as
   unresolved.

## Alternatives

- **Permission rules only.** Simple, but text matching cannot see the current branch, option
  abbreviations, or wrapped commands, and it cannot read a commit message from a file.
- **Shell-form hook scripts per shell** (`.sh` and `.ps1`). Two implementations of the same
  rules, and shell-form hooks depend on whether Git Bash is installed.
- **Hook filtered with `if: "Bash(git *)"`.** Fewer hook runs, but the filter uses the same
  fragile text matching as permission rules and would skip wrapped or compound commands.
- **Relying on the git `commit-msg` hook alone.** It does not run when hooks are bypassed or not
  installed, and it does not cover pushes or pull requests.

## Consequences

- Agents write commit messages and pull request bodies to files (`-F`, `--body-file`) or use a
  quoted heredoc or single-quoted here-string. CLAUDE.md documents this.
- The `*--no-verify*` deny rule matches message text too, so messages are passed through files.
- Each shell call pays the hook start-up cost: about 0.1 to 0.2 s, and about 0.5 s for a guarded
  commit, which scans the repository for emoji.
- A call that creates its directory, or a repository outside an existing one, and then commits in
  it (`git init && git commit`) is blocked; the two steps run as separate calls.
- The parser is an approximation of three shells. Commands hidden in script files or
  interpreters remain out of reach; the server-side layers in T2 cover `main`.
- Tested with Claude Code 2.1.340. Hook and permission behavior depends on the installed version
  and is rechecked when Claude Code changes.
- The minimum supported version is Claude Code 2.1.295, the first release in which
  `onFailure: "block"` makes a failing command hook block the call; older versions let the call
  through. `scripts/check_claude_version.py` enforces the minimum in `uv run just check` and
  `uv run just doctor` (ADR 0004).
