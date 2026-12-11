---
paths:
  - ".github/workflows/**"
---

# GitHub Actions workflows

Workflows run with repository credentials, so every change to them is security relevant.

- Pin every third-party action to a full 40-character commit SHA, with the release tag in a
  trailing comment: `uses: actions/checkout@<sha> # v4.2.2`. Tags and branches can be moved by
  the action's owner; a SHA cannot.
- Declare `permissions:` at the top level with the least access, normally `contents: read`.
  Grant anything more per job, only where the job needs it, and say why in a comment.
- Never use the `pull_request_target` trigger. It runs with write access and secrets in the
  context of the base repository while it can check out untrusted pull request code.
- Do not interpolate untrusted context (`github.event.*` titles, bodies, branch names) directly
  into `run:` scripts. Pass it through `env:` and quote the variable.
- Set `persist-credentials: false` on `actions/checkout` unless a later step must push.
