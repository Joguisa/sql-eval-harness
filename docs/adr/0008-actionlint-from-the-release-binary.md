# ADR 0008: Lint workflows with the official actionlint binary, pinned by checksum

- Status: accepted
- Date: 2026-12-10

## Context

A broken workflow file is rejected by GitHub only after it is pushed, and with branch protection
(ADR 0007) a broken required job blocks every merge. actionlint catches syntax errors, invalid
contexts such as `runner` in a job-level `env` (which broke a T2 push), expression type errors,
and, with shellcheck, problems in `run:` scripts. It is a Go program. The PyPI package
`actionlint-py` wraps it, but it publishes only an sdist whose build runs third-party code and
fetches unpinned build dependencies, so it would add an unreviewed supply chain to the dev
environment.

## Decision

1. A CI job `actionlint` downloads the official release archive for a pinned version, verifies
   it against a SHA-256 written in `ci.yml`, and only then unpacks and runs it, the same way the
   `gitleaks` job installs gitleaks. It uses the workflow's `contents: read` permission and a
   checkout without persisted credentials.
2. shellcheck, preinstalled on the runner, makes actionlint check the `run:` scripts; the job
   prints its version first, so it fails rather than silently skipping those checks if an image
   update removes it.
3. `actionlint` is a required check of `main` (`REQUIRED_CHECKS` in `scripts/setup_repo.py`).
4. `tests/test_pinned_binaries.py` fails if a downloaded tool loses its pinned version or
   literal checksum, if the checksum is verified after unpacking, or if a new download is added
   without a pin.

## Alternatives

- `actionlint-py` as a dev dependency with a `just` recipe: rejected for the build-time supply
  chain above, and because it would run the linter only where a developer chooses to.
- The `rhysd/actionlint` Docker image or a third-party action: adds a moving dependency that
  `persist-credentials` and SHA pinning do not cover as directly as a verified archive.
- `go install` at a pinned version: needs a Go toolchain on the runner and builds from source on
  every run.

## Consequences

- Workflow mistakes fail on the pull request instead of after the merge.
- Updating actionlint means changing the version and the checksum together; Dependabot does not
  track it. The checksum comes from the release's `checksums.txt`, compared with an independent
  download before it is committed.
- actionlint reads `.github/actionlint.yaml` from the pull request checkout, unlike the gitleaks
  configuration; that path is inside the `.github/` manual-review boundary of ADR 0006.
- Adding the check to `REQUIRED_CHECKS` takes effect only after the owner runs
  `uv run just setup-repo`; until then `setup-repo --dry-run` reports the new check as a change.
