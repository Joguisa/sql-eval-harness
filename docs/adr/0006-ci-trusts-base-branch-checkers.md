# ADR 0006: CI judges pull requests with the checkers of the base branch

- Status: accepted
- Date: 2026-12-09

## Context

The checkers in `scripts/` decide whether a pull request follows the rules. If CI ran the copies
from the pull request, a change that weakens a checker would also approve itself. The same holds
for configuration the checkers read, such as the emoji exception list and the test patterns in
`pyproject.toml`, and for the gitleaks allowlist and ignore files.

`.claude/rules/github-workflows.md` forbids the `pull_request_target` trigger, the only trigger
that runs the workflow file from the base branch. With the `pull_request` trigger, GitHub reads
the workflow file from the pull request itself. Required workflows that a pull request cannot
change exist only as organization rulesets on GitHub Team and Enterprise; this repository belongs
to a personal account.

## Decision

1. The `pr-gates` job checks out the base commit into `base/` and the head commit into `pr/`,
   both without persisted credentials. It runs only the base copies of the checkers, with the
   system Python (`python -E -s`), with `pr/` as the working directory and the base
   `pyproject.toml` as `--config`. Nothing from `pr/` is executed or imported. The title, body,
   and branch name reach the checkers through environment variables and a file outside `pr/`.
2. `pr-gates` checks the PR title, the PR body, the branch name, every commit message, emoji in
   every tracked file, and existing tests changed without a justification.
3. The `check` job runs the full `uv run just check` of the pull request on its head commit. It
   tests the code as changed, so it necessarily runs the pull request's own scripts; `pr-gates`
   is the job that cannot be weakened by them.
4. The `gitleaks` job scans every commit of every branch with a checksum-pinned binary, a
   configuration written by the workflow (default rules), an empty ignore path, and
   `--ignore-gitleaks-allow`, so files in the pull request cannot hide a finding.
5. The workflow file itself is a manual-review boundary. `.github/CODEOWNERS` assigns
   `.github/`, `.claude/`, `scripts/`, and the build configuration to the owner. Branch
   protection can require code owner review; `setup_repo.sh` (T2, second part) offers it behind
   `--require-code-owner-review`, off by default, because with a single owner it would block the
   owner's own merges.
6. Pull requests opened by Dependabot skip two `pr-gates` steps, the branch name and the
   description, and the length rule of the title step. The two steps are skipped because
   Dependabot names branches `dependabot/...` and writes its own description, and neither can be
   configured. The condition is
   `github.event.pull_request.user.login != 'dependabot[bot]'`: the pull request author, which
   only the Dependabot app can be. It never uses `github.actor`, which is the account that
   triggered the run, so a person re-running a job does not change the outcome. The title is
   still checked (`build(deps):` and `ci(deps):` prefixes in `.github/dependabot.yml`), except
   for its length: Dependabot composes titles such as "... across 1 directory with 4 updates",
   and no setting bounds their length. A second title step, run only for that author, passes
   `--ignore-title-length`; the squash title typed at merge is the remaining limit (ADR 0032).
   Commit messages, emoji, test changes, `just check`, and gitleaks still apply. Inside commit
   messages the checker skips the body line width, and the header length of headers without
   ` (#N)`, for commits authored by the Dependabot address (ADR 0032). `tests/test_workflows.py`
   pins the conditions, the exempt steps, and the absence of `github.actor`.

## Alternatives

- **`pull_request_target`.** Runs the base workflow, which closes the gap, but it runs with write
  access and secrets, and one mistaken checkout of the pull request turns it into code execution
  with those rights. Forbidden by the repository rules.
- **A guard job that fails when a pull request touches `.github/workflows/`.** The pull request
  can delete the guard in the same change, so it adds friction without a boundary.
- **Organization required workflows.** Not available to a personal account.
- **No Dependabot exemption.** Dependabot pull requests could never pass, and once the checks
  are required they could not be merged.
- **Dependabot alerts only.** Keeps the gates uniform but gives up automatic version updates.

## Consequences

- A pull request that weakens a checker in `scripts/` still fails `pr-gates`; the weakened
  version applies only after it is merged.
- A pull request that edits `.github/workflows/ci.yml` can disable any job. Only review catches
  it. Requiring code owner review makes that review mandatory once the agent uses its own
  identity (a fine-grained token), so that the owner is a reviewer distinct from the author.
- A change to a checker cannot be validated by `pr-gates` in the same pull request; its own tests
  in the `check` job cover it.
- Dependabot pull requests pass `pr-gates` without the branch and description conventions. A
  person cannot open a pull request as `dependabot[bot]`, so the exemption does not extend to
  other authors.
