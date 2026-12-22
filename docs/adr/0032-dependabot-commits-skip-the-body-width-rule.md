# ADR 0032: Dependabot commits skip the body width rule

- Status: accepted
- Date: 2026-12-21

Backported from agentic-repo-template ADR 0014

## Context

A Dependabot commit message carries release note and comparison URLs, and some lines are longer
than the 100-column body rule (the grouped actions update of pull request #17 has lines of 185,
144, and 144 characters). Dependabot cannot be configured to wrap them, so the `pr-gates` step
"Commit messages" and the local `commits` recipe, both range mode, fail such a pull request, and
a required check blocks it from merging.

ADR 0006 already exempts the branch name and description steps by pull request author. This
decision is narrower: one rule, inside the checker, decided per commit.

The repository merges by squash with the title `PR_TITLE` and an empty message
(`MERGE_SETTINGS` in `setup_repo.py`), and merge commits and rebase merges are disabled. The
commits of a pull request, and their bodies, never reach `main`.

## Decision

`check_commit_msg.py --range` skips the body line width rule for a commit whose author address
matches `^[0-9]+\+dependabot\[bot\]@users\.noreply\.github\.com$` (`is_dependabot_author`).
`validate_message` takes a keyword-only `check_body_width`, true by default, so the `commit-msg`
hook, the `git commit` check of the PreToolUse hook, and every other caller keep the old behavior.

Everything else still applies to those commits: the header format, type, imperative mood and
72-character limit, the blank line after the header, ASCII only (and so no emoji), and the ban on
attribution lines.

The address is read with `%ae`, the author address as stored, not `%aE`, which `.mailmap` can
rewrite. The committer is not consulted: GitHub records itself as the committer of a Dependabot
commit.

## The squash commit on main

The range check also runs on every push to `main`
(`.github/workflows/main-commits.yml`, ADR 0023). GitHub records the pull request author as the
author of a squash commit, so the squash commit of a Dependabot pull request skips the width rule
there too. Its body is blank by default, so this matters only when the owner writes one at merge
time: a long line in that body is not reported. Every other rule still runs on it, and the
`squash-message` job and its workflow are unchanged.

## Forgery and the accepted risk

The author of a commit is a free text field. Anyone who can push a branch can write the
Dependabot address into a commit and lose the width limit for that commit. This is accepted
because the exemption cannot be used for anything else:

- The rule is cosmetic. A long line is not an injection, a leak, or a policy bypass, and the
  other rules that matter (ASCII, emoji, attribution, header) still run on the forged commit.
- Squash merge discards the branch commits, so a forged commit leaves no trace in the history
  that the rule protects.
- The pull request still faces the gates that do not depend on the author: gitleaks, the title,
  the test changes check, and `check`. Branch protection requires them before a merge.

The pull request author (`github.event.pull_request.user.login`) is a stronger signal, and ADR
0006 uses it for the steps that CI skips. It is not used here because the checker also runs
locally and reads commits, not the event, and because a `--range` argument must stay enough to
reproduce the CI result. The workflow is unchanged, so `tests/test_workflows.py` still pins that
the gated steps never mention Dependabot.

## Alternatives

- **Skip the "Commit messages" step for Dependabot pull requests in `ci.yml`.** It also skips the
  header, ASCII, and attribution rules, which must stay, and it does not fix the local `commits`
  recipe.
- **Match free text, such as a `Signed-off-by: dependabot[bot]` line or a `dependabot/` branch.**
  Both are easier to forge than the author address and they are not what git records as the
  author.
- **Raise the limit for every commit.** It weakens the rule for people to fix one bot.
- **Wrap or rewrite Dependabot's messages.** Dependabot has no option for it, and rewriting its
  commits breaks its ability to update the branch.

## Consequences

- The commit message check of a Dependabot pull request passes once this change is on `main` and
  the pull request is rebased on it: `pr-gates` runs the checker of the base branch, and the
  `check` job runs the one on the pull request branch. The title gate is separate: a title over 64
  characters still has to be shortened (ADR 0031).
- The exemption keys on data that a committer controls. If the width rule ever protects
  something that a forged commit could harm, such as a tool that parses commit bodies, key the
  exemption on the pull request author as well, or drop it.
- Dependabot messages can contain release notes with non-ASCII text or a line that looks like an
  attribution trailer. Those commits fail the gate by design; the remedy is to close that pull
  request and update the dependency by hand.
