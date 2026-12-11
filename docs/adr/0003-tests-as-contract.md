# ADR 0003: Existing tests are a contract that changes only with a written justification

- Status: accepted
- Date: 2026-12-09

## Context

An agent asked to make a failing build pass can edit or delete the test instead of fixing the
code. Review catches some of these changes, but a modified assertion in a long diff is easy to
miss. The specification requires that existing tests change only with an explanation in the
`Test changes` section of the pull request.

## Decision

1. `scripts/check_test_changes.py` lists test files that existed at the merge base and were
   modified, deleted, or changed type on the branch:
   `git diff --no-renames --diff-filter=MDT <merge-base> HEAD`. Renames are disabled so that a
   renamed and edited test shows up as a deletion instead of escaping the filter.
2. Test files are matched by glob patterns in `[tool.check-test-changes]` in `pyproject.toml`
   (by default `tests/`, `test_*.py`, `*_test.py`, `conftest.py`). Fixtures under `tests/` count.
   New test files never need a justification.
3. When such files exist, the pull request body must contain a `## Test changes` section whose
   text, without HTML comments, is not empty and not a placeholder such as "None" or "N/A".
4. The check runs in three places: `uv run just check [body-file]` locally, the PreToolUse hook
   on `gh pr create` with the real body, and CI on every pull request from T2 on.

## Alternatives

- **Forbid any change to existing tests.** Too strict: renames, refactors, and fixes to wrong
  tests are legitimate.
- **Require a commit trailer instead of a PR section.** Keeps the justification with the commit,
  but squash merge flattens commits, and the PR body is where reviewers already look.
- **Content-aware checks** (for example, comparing assertion counts). Cheap to fool and noisy;
  the justification plus human review is the control.

## Consequences

- A plain `uv run just check` fails on a branch that touched existing tests until the PR body
  file is passed; this is intended, because the justification is part of finishing the task.
- The check cannot judge whether a justification is good; review does.
- Until T2, enforcement is local (the `check` recipe and the agent hook); CI enforcement arrives
  with the GitHub Actions workflow.
