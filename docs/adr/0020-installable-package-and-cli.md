# ADR 0020: An installable package with an `evalh` command that estimates before it spends

- Status: accepted
- Date: 2026-12-10

## Context

Until M1 the package was only importable from the tests (`package = false`). A run needs a
command the owner can start, resume, and stop, and project rule 4 requires that no live run
starts without `evalh estimate` and the spending cap of the run configuration. The command must
also refuse cleanly, before any call, when the key is missing or a price is unknown.

## Decision

1. **Packaging.** The project is built with `uv_build` (a build-time requirement, not a runtime
   dependency), `package = true`, and a console script `evalh = "evalh.cli:main"`. Commands run
   as `uv run evalh ...`; `python -m evalh` works too.
2. **Commands.** `evalh estimate CONFIG` prints the estimate per model and checks it against the
   cap. `evalh run CONFIG` always computes the same estimate first and refuses (exit 2) when the
   expected cost times the safety factor exceeds the remaining cap (ADR 0018); then it asks for
   confirmation unless `--yes` is given or the run is free. Typer parses arguments; rich prints
   tables. Exit codes: 0 completed, 2 refused, 3 incomplete (retries exhausted), 4 aborted,
   130 interrupted (the run can be resumed with `--resume`).
3. **Order of checks.** Config, suite, and pricing are validated; the estimate skips trials
   already recorded or served by the cache; the cap is what remains of the run cap and of the
   day cap (UTC day, all runs in the store); stale prices are shown and force a confirmation;
   providers are built, so a missing key refuses before the run row exists; only then is the
   run opened. In replay mode no provider is built at all.
4. **Locations.** The store is `runs/evalh.sqlite`, each run's JSON event log is
   `runs/<run_id>.jsonl` (written through `configure_logging`, ADR 0014), and the cache is
   `.evalcache/`; all are ignored by git and can be overridden by options.
5. **Placeholder request.** Until the text2sql task (M2), every case is asked with one fixed
   system prompt and the question as the user message.

## Alternatives

- **`python -m evalh` with `package = false`** and a `PYTHONPATH`: no build backend, but every
  command needs the path set, and resolution differs between the shell and the tests.
- **argparse**: no dependency, but typer and rich are approved and give typed options and
  readable tables at no design cost.
- **An `estimate` that must be run separately before `run`**: easy to skip; running it inside
  `run` makes the rule impossible to forget.

## Consequences

- The package version and dependency versions recorded in each manifest come from the installed
  metadata.
- A run interrupted with Ctrl+C keeps every trial recorded so far and its status stays
  `running` until it is resumed; the resume re-estimates only what is left.
