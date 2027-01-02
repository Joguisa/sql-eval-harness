# ADR 0007: Configure the repository and protect main with an owner-run, idempotent script

- Status: accepted
- Date: 2026-12-09

## Context

The CI of ADR 0006 turns a pull request red, but only branch protection turns a red check into a
blocked merge. The specification asks for a `setup_repo.sh` that protects `main`, enforces
squash merges, and enables Dependabot alerts, secret scanning, and code scanning, idempotently and
with a dry run. ADR 0001 decided that scripts the specification describes as bash are written in
Python with the standard library. CLAUDE.md reserves repository settings for the owner, and the
agent's deny rules block `gh api` writes.

The repository is public on a personal GitHub Free account: branch protection, secret scanning,
push protection, and CodeQL are available; rulesets for personal accounts are not documented as
available on private repositories, so classic branch protection is used.

## Decision

1. `scripts/setup_repo.py`, run as `uv run just setup-repo [--dry-run]`, reads the current state
   through `gh api`, prints every difference from the desired state, and applies only those
   differences unless `--dry-run` is given. A second run reports no changes.
2. It refuses to run unless the `gh` credential is an admin of the repository. It is run by the
   owner, never by the agent: the agent's own token (SECURITY.md) has no admin rights, and the
   agent only runs `--dry-run`, which is read-only.
3. Merge settings: squash only, branch deleted after merge, squash commit title from the PR title,
   empty squash body (the owner pastes the PR's `Squash message` section).
4. Security: Dependabot alerts and security updates, secret scanning, and push protection. Code
   scanning is the CodeQL workflow (advanced setup); the script warns if GitHub's default setup
   is enabled, because the two conflict.
5. Protection of `main`:
   - Required checks `pr-gates`, `check`, `gitleaks`, `actionlint` (added by ADR 0008),
     `codeql (python)`, and `codeql (actions)`,
     each bound to the GitHub Actions app (id 15368), so a commit status with the same name from
     another source does not satisfy it. `tests/test_setup_repo.py` fails if these names stop
     matching the workflow jobs.
   - Branches must be up to date before merging (`strict`), linear history, no force pushes, no
     deletion.
   - Pull requests are required, with zero approvals by default. `--require-code-owner-review`
     requires one approving review from a code owner (`.github/CODEOWNERS`); it is off by default
     because with a single owner, who would also be the author, it blocks every merge.
   - `enforce_admins` is on: the owner cannot push to `main` or merge a red pull request either.

## Alternatives

- **A bash script, as the specification names it.** Superseded by ADR 0001: Windows has no bash
  by default, and the gate scripts are Python.
- **Repository rulesets.** Newer and more flexible, but their availability for personal accounts
  is not documented for private repositories, and the template should work after a visibility
  change in either direction. Classic protection covers every rule the specification lists.
- **Admins exempt from protection.** Keeps an emergency path for the owner, but lets a red pull
  request be merged by mistake. The owner can still relax the protection in the settings when
  needed; that is an explicit act.
- **Applying changes without a dry run.** The script prints each change; `--dry-run` is the
  documented first step.

## Consequences

- After the script runs, no change reaches `main` without a pull request whose required checks
  pass, including changes by the owner.
- Renaming a CI job or a CodeQL language requires updating `REQUIRED_CHECKS` in the same pull
  request; the test fails otherwise. A required check that never reports blocks every merge.
- Dependabot pull requests must also pass the required checks; ADR 0006 limits their exemption
  to the branch name, the description, and the title length.
- Revisit when rulesets become available for this account type, or when a second maintainer makes
  code owner review practical by default.
