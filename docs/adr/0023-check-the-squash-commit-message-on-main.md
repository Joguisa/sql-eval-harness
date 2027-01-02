# ADR 0023: Check the squash commit message after it lands on main

- Status: accepted
- Date: 2026-12-17

## Context

Every change enters `main` as a squash commit. The repository settings pre-fill its title with
the pull request title and leave its body blank (`scripts/setup_repo.py`), so the owner writes
the body in the GitHub web interface at merge time. No gate sees that message:

- `pr-gates` and `check` validate the branch commits and the pull request title, before the merge.
- On a push to `main`, `uv run just check` validates `origin/main..HEAD`, which is empty.
- The commit-msg hook runs only for local commits.

Running `scripts/check_commit_msg.py` over the history of `main` shows that 5 of its 10 commits
(#1, #2, #8, #9, #12) have a body written as one paragraph of 300 to 390 characters, while the
convention allows 100 per line.

## Decision

A separate workflow, `.github/workflows/main-commits.yml`, runs on every push to `main` and
validates the commits of that push (`github.event.before..github.sha`) with the same checker and
the system Python, as `pr-gates` does. It reports after the merge; it cannot prevent one.

- It is its own workflow because `ci.yml` cancels runs in progress on the same ref, and two
  merges close together would leave the first commit unchecked.
- It checks only the pushed commits, so the five existing violations are not reported again.
- The workflow adds no exemption for Dependabot: the squash body is blank by default. The checker
  itself skips the body line width for commits authored by Dependabot, squash commits included,
  and keeps the header limit on a header that ends with ` (#N)` (ADR 0032). The pull request
  title gate does not limit the length of Dependabot titles (ADR 0006), so this workflow reports
  a long one that was not shortened at merge time.

The squash title gains a ` (#N)` suffix that GitHub appends and the checker counts. The number
is not known when the title is written, so the pull request title gate reserves room for a
four-digit number, the 8 characters of ` (#9999)`, and limits a title to 64 characters
(ADR 0031).

## Alternatives

- **Pre-fill the body with the pull request body (`PR_BODY`)**: the whole template, checklist
  included, would land in the commit.
- **Pre-fill the body with the branch commits (`COMMIT_MESSAGES`)**: each message is already
  validated, but several commits produce a long body that must still be edited by hand, and
  the owner keeps the freedom to write a different one.
- **A merge queue**: it would check the squash commit before it lands, but it adds a required
  workflow event and a queue for a repository with one owner.
- **Strip the suffix in the checker**: it changes a guarded checker and its tests, so it was
  left out of this change and tracked in
  [issue #13](https://github.com/Joguisa/sql-eval-harness/issues/13). ADR 0031 resolves the issue
  with a title limit instead.

## Consequences

- A red `squash-message` check on `main` means the last merge broke the message convention. The
  commit stays, because `main` is never rewritten; the next merge should follow the convention.
- Pasting the "Squash message" section of the pull request, already wrapped at 100 characters,
  is the simplest way to stay green.
- Revisit if the repository moves to an organization with rulesets or a merge queue.
