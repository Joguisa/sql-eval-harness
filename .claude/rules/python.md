---
paths:
  - "**/*.py"
  - "**/pyproject.toml"
---

# Python code

The gates are `ruff format --check`, `ruff check` (including commented-out code, `print`, TODO
format, and public-API docstrings), `mypy --strict`, `pytest` with `hypothesis`, and
`codespell`. They are recipes in the `justfile`; tool versions are pinned in `uv.lock`.

- Fix lint and type errors in the code. A `# noqa` or `# type: ignore` names the rule and says
  why on the same line; never add one to make a gate pass silently.
- Do not widen `ignore`, `per-file-ignores`, or `exclude` in `pyproject.toml`, and do not relax
  `mypy` strictness, without saying why in the pull request.
- Run tools through `uv run` so the pinned versions apply. A new dependency goes through
  `uv add`, updates `uv.lock`, and needs a note in the pull request (CLAUDE.md, rule 8).
- Scripts in `scripts/` and hooks in `.claude/hooks/` use the standard library only (ADR 0001).
- Public functions carry a docstring of one to three lines; private helpers and tests do not.
  Libraries log through `logging`, never `print`.
- Keep pure logic separate from I/O so it can be tested without mocks; patch `subprocess` or the
  file system only at the boundary.
