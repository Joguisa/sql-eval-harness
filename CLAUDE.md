# Agent Rules

These rules apply to every AI coding agent working in this repository. They are enforced by
tooling where possible (hooks, CI, branch protection); this file is the guide.

## Rules

1. **Git.** The agent may create branches, commit, push to working branches, and open pull
   requests, following the conventions below. The agent **never** pushes to `main`, force
   pushes, creates tags or releases, or changes repository settings. Those actions belong to
   the owner.
2. **Language.** Everything written to the repository is in professional English: code,
   comments, docstrings, documentation, ADRs, commits, pull requests, issues, and branch names.
3. **No emojis** in any file, commit, pull request, or log message.
4. **No co-authorship or attribution.** No `Co-Authored-By`, no "Generated with", and no tool
   trailer in commits or pull requests.
5. **Secrets.** Never write, print, or log credentials. API key variables use project-specific
   names (for example `<PROJECT>_ANTHROPIC_API_KEY`), never `ANTHROPIC_API_KEY`, so that Claude
   Code does not bill against the API by mistake.
6. **Protected tests.** Do not modify or delete existing tests to make them pass. If a test must
   change, explain why in the "Test changes" section of the pull request.
7. **Comments.** Only to explain *why*, never *what* (see "Comment policy").
8. **Dependencies.** Do not add any dependency without a note in the pull request and, when
   relevant, an ADR.
9. `uv run just check` must pass before any task is considered done. When existing tests
   changed, pass the pull request description file: `uv run just check <body-file>`.
10. Ask before changing the architecture or public contracts.

## Project rules

These rules are specific to sql-eval-harness and add to the rules above.

1. **Anthropic key.** The key lives in `EVALH_ANTHROPIC_API_KEY`, in `.env` (ignored by git) and
   documented with an empty value in `.env.example`. It is passed explicitly to the client.
   Never read, set, or export `ANTHROPIC_API_KEY`: Claude Code reads that variable and would
   bill the API instead of the subscription. Do not export the key in a shell profile.
2. **Logging.** Configure logging only with `evalh.logging_setup.configure_logging`, which
   redacts secrets (ADR 0014). Never log settings objects, request headers, or raw client
   configuration.
3. **No real API calls in tests or CI.** Tests use `FakeProvider` and versioned fixtures. Tests
   that need a real API are marked `live` and are excluded by default and in CI. Nothing may
   require a real key to pass `uv run just check`.
4. **Spending.** No live run starts without `evalh estimate` and the spending cap of the run
   configuration.
5. **Data.** Only public or synthetic data. No data, names, or schemas of any company.
6. **Decisions.** Each relevant design decision is recorded as a short ADR in `docs/adr/`. The
   project's own ADRs continue the inherited numbering from 0013.
7. **Approved dependencies.** Without asking, only these may be added (each still needs the note
   of rule 8 above): `pydantic`, `pydantic-settings`, `typer`, `rich`, `anthropic`, `httpx2`,
   `tenacity`, `sqlglot`, `jinja2`, `matplotlib`, `numpy`, `scipy`, `pytest-asyncio`,
   `import-linter`, `types-PyYAML`. Ask before adding anything else.
8. **Commit scopes.** Optional, lowercase, from: `providers`, `runner`, `tasks`, `scoring`,
   `reporting`, `cli`, `suite`, `docs`, `ci`, `deps`.

## Commits, branches, and pull requests

- Strategy: GitHub Flow. `main` is always deployable; every change lives on a short-lived branch
  and enters through a pull request with squash merge.
- Commit message format (Conventional Commits): `type(scope): description`.
  - Types: `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `ci`, `build`, `perf`.
  - Breaking changes: `!` after the type or scope, or a `BREAKING CHANGE:` footer.
  - Description: imperative mood, lowercase first letter, no trailing period, first line at
    most 72 characters.
  - Optional body after a blank line, lines at most 100 characters, explaining why. Commits
    authored by Dependabot are exempt from the line width, and from the header limit when the
    header has no ` (#N)` suffix (ADR 0032).
  - The whole message must be ASCII.
  - Forbidden: attribution trailers, `--no-verify`, amending or rebasing published commits.
  - One commit is one logical change that builds and passes `uv run just check`. Do not mix
    refactoring with functional changes.
- Branch names: `type/short-kebab-description`, for example `feat/runner-resume`.
- Pull request title follows the commit format and is at most 64 characters, so that the squash
  suffix ` (#N)` keeps the commit header within 72 (ADR 0031). The description follows
  `.github/pull_request_template.md`: `What`, `Why`, `How it was tested`, `Test changes`
  (mandatory when existing tests are touched), `Risk`, and `Squash message` (the proposed squash
  commit body: at most 5 lines, ASCII), plus the checklist of critical areas.

## Guardrails

These rules are enforced, not only documented. Details and known gaps are in
[docs/AGENT_WORKFLOW.md](docs/AGENT_WORKFLOW.md) and ADRs 0002 and 0003.

- `.claude/settings.json` disables commit and pull request attribution and denies, for both the
  Bash and the PowerShell tool: pushes to `main`, force pushes, `--no-verify`, tags, releases,
  merges, pull request edits, repository changes, and write requests through `gh api`.
- `.claude/hooks/pre_tool_use.py` inspects every shell command before it runs and blocks
  `git commit`, `git push`, and `gh pr create` calls that break the conventions, with the reason.
  It reuses the checkers in `scripts/`.
- Ask rules make edits to `.claude/settings*.json`, `.claude/hooks/**`, `.git/**`, and
  `scripts/check_*.py` prompt the owner in every interactive mode (ADR 0004).
- `.claude/hooks/post_tool_use.py` formats every file an Edit or Write call changes (ruff,
  `dotnet format whitespace`). It never blocks; files changed through the shell are not formatted.
- `.claude/hooks/config_change.py` blocks reloads of project and local settings during a
  session. The block is silent; restart Claude Code to apply a settings change.
- `.env` and `.env.*` are denied to the file tools; `.env.example` stays readable.
- Claude Code 2.1.295 or later is required; `uv run just doctor` checks it.
- Git hooks (`uv run just setup`) and `uv run just check` apply the same checks to every commit.

How to work with them:

- Commit with the message in a file: write it first, then `git commit -F <file>`. A quoted
  heredoc (`-m "$(cat <<'EOF' ... EOF)"`) or a PowerShell single-quoted here-string also works.
  Messages that depend on variables or an editor are blocked because the hook cannot read them.
- Never mention the no-verify flag inside a command line, even in a message: the deny rule
  matches the whole command text. Put such text in a file.
- Work on a branch named `type/short-kebab-description`; commits on `main` are blocked. Create
  or switch the branch in its own command before committing.
- Push with an explicit branch, for example `git push -u origin feat/runner-resume`. Do not set
  `main` as the upstream of a feature branch.
- Open pull requests with `gh pr create --title "<type(scope): description>" --body-file <file>`.
  `--fill`, `--web`, `--editor`, and `--template` are blocked. The hook validates the title, the
  body sections, and the test changes justification against `origin/<base>`.
- Do not edit the guarded files through the shell to avoid the prompt, and do not read secrets
  files through the shell or an interpreter.
- If a hook blocks a call, fix the cause. Do not try another form of the same command to get
  around it; report the block instead if the rule seems wrong.

## Models

Model and effort selection per task type is in [docs/AGENT_WORKFLOW.md](docs/AGENT_WORKFLOW.md).
Review a change with a different model than the one that wrote it.

## Comment policy

Code explains itself through names and structure. A comment answers *why*, not *what*.

Allowed: a non-obvious constraint, a design decision with the discarded alternative, a
workaround for an external bug, an invariant, or a reference to an ADR, issue, or specification.

Not allowed: comments that restate the code, commented-out code, decorative section banners,
references to AI, the conversation, or "the user", and `TODO` or `FIXME` without an issue link
and author.

Docstrings: public API only, one to three lines, parameters only when the types do not make
them evident. Private and trivial functions have no docstring.
