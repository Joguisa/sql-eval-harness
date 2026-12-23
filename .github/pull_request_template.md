## What

<!-- The change in one or two sentences. -->

## Why

<!-- The problem it solves or the decision it implements. Link the issue or ADR. -->

## How it was tested

<!-- Commands run and their result, for example `uv run just check`. -->

## Test changes

<!--
Mandatory when existing tests are modified or deleted (scripts/check_test_changes.py).
Name each changed test file and explain why the change is correct rather than a way to make the
suite pass. Write "None." when no existing test changed.
-->

## Risk

<!-- What could break, who would notice, and how to roll back. -->

## Squash message

<!--
The proposed commit body for the squash merge: at most 5 lines, ASCII, at most 100 characters
per line, explaining why. The pull request title becomes the commit header with ` (#N)` added.
-->

## Critical areas touched

- [ ] Authentication
- [ ] Permissions
- [ ] Data
- [ ] Secrets
- [ ] Migrations
- [ ] Configuration
- [ ] Guardrail files (`.claude/`, `scripts/`)
