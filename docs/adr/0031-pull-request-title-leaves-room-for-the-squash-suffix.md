# ADR 0031: Pull request titles leave room for the squash suffix

- Status: accepted
- Date: 2026-12-21

Backported from agentic-repo-template ADR 0013

## Context

The repository merges by squash with the title setting `PR_TITLE` and an empty message
(`setup_repo.py`). GitHub appends ` (#N)` to the title, so the pull request title becomes the
header of the commit on `main`. The commit header limit is 72 characters, and range mode counts
the suffix against it. The title gate checked the title alone, so a title of 65 to 72 characters
could pass before the merge and produce a commit on `main` that the `squash-message` check of
ADR 0023 rejects afterwards
([issue #13](https://github.com/Joguisa/sql-eval-harness/issues/13)).

The pull request number is not known when the title is written: `gh pr create` runs the hook
before the pull request exists, and the CI step runs the checker from the base branch, which
cannot learn a new flag from the pull request that adds it (ADR 0006).

## Decision

A pull request title is validated with `validate_title`: every header rule plus a maximum of
`MAX_HEADER_LENGTH` minus the length of ` (#9999)`, which is 64 characters. The reserve is a fixed
worst case of a four-digit number, so the same rule applies in CI (`--title`) and in the
`gh pr create` hook, and it needs no change to the workflows.

Commit headers keep the 72-character limit, and range mode is unchanged: it still counts the
suffix against 72, which a title within 64 characters always satisfies. Dependabot is the
exception: CI does not check the length of its titles, nor range mode the headers of its branch
commits (ADR 0006, ADR 0032).

## Alternatives

- **Reserve exactly the length of the real ` (#N)`, with the number from the event.** Exact, but
  the hook cannot know the number, the workflow would pass a flag that the base checker does not
  accept yet, and the two entry points would apply different limits.
- **Make range mode accept a trailing ` (#N)` and validate the rest against 72.** It needs no
  title rule, but commits on `main` would exceed the documented 72 characters.
- **Lower the header limit to 64 for every commit.** It also constrains commits that are
  squashed away, which have no suffix.

## Consequences

- Titles of 65 to 72 characters are rejected even when the real number is short. The cost is a
  slightly shorter title, and the benefit is that a title which passes cannot fail after the
  merge because of the suffix.
- The reserve assumes pull request numbers below 10000. Raise `SQUASH_SUFFIX_RESERVE` when a
  repository passes that, or when the squash title setting changes.
- Dependabot writes its own titles, and a grouped update can exceed 64 characters. CI skips the
  title length for those pull requests (ADR 0006), so the owner shortens a long title when
  writing the squash message.
