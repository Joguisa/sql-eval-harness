# ADR 0015: Trials keyed by a content hash, stored once per run as soon as they end

- Status: accepted
- Date: 2026-12-10

## Context

A run expands into models x variants x cases x repetitions and may take hours and dollars. It
must survive interruption (Ctrl+C, a crash, a budget stop) and resume without calling the model
again for a trial already recorded, and without leaving a planned trial unrecorded when the run
reports success. Resume can only skip what it can identify, so trial identity and the store's
write rule are one decision.

## Decision

1. **Trial key.** `evalh.runner.plan.trial_key` is the SHA-256 of the canonical JSON (sorted
   keys, no whitespace, ASCII) of the key scheme version, the case id, the full `ModelSpec`, the
   `Variant`, the repetition index, and the rendered `Request`. A test pins one key value, so
   any change to the hashing must bump `TRIAL_KEY_SCHEME` on purpose. The readable model key is
   `provider/model`; a plan with two specs sharing it is rejected, as are duplicate case ids and
   variants.
2. **Run identity.** A run id names one execution of one configuration. The run row stores the
   `RunManifest`, including the hash of the configuration. Resuming a run with a different
   configuration hash is refused, because its trial keys would no longer match.
3. **Store.** One SQLite file, schema version in `PRAGMA user_version`, WAL journal, foreign keys
   on. Table `trials` has the primary key `(run_id, trial_key)` and is written with
   `INSERT ... ON CONFLICT DO NOTHING`, one autocommitted statement per trial, as soon as the
   trial ends. The full `Trial` is stored as zlib-compressed JSON, next to the columns that
   queries need (case, model, repetition, error kind, cost, cache hit, completion time).
4. **Only terminal outcomes get a row.** A trial is terminal when it has a completion or a
   `ContentRefused` error, which is a property of the model and request and is reported as such.
   No row is written for:
   - a trial cancelled in flight (interrupt or budget stop);
   - a trial whose retries were exhausted on `RateLimited` or `Transient` errors: it stays
     pending, the run ends as `incomplete`, and a resume runs it again;
   - a `Fatal` error: the runner aborts the whole run, because in a benchmark a fatal error means
     a misconfiguration (credential, model id, parameters, prompt length) that would bias or
     waste every later trial. The owner fixes the cause and resumes.
5. **Resume** computes the plan again, subtracts `recorded_keys(run_id)`, and runs the rest. A run
   is `completed` only when every planned key has a row; otherwise it ends `incomplete` or
   `aborted`.

Together these give the guarantee: no trial is recorded twice (primary key), and no planned
trial is silently lost (the difference between plan and rows is always the pending set, and the
run status says whether it is empty).

## Alternatives

- **Run id derived from the configuration hash**: resume would need no argument, but running the
  same configuration twice on purpose (to measure drift between model versions) would be
  impossible.
- **Key by `(case, model, variant, repetition)` without the request**: a change to a prompt
  template would silently reuse trials made with the old prompt.
- **Recording every error as a row and adding `--retry-errors`**: one flag more, and a transient
  outage would be recorded as a model failure unless the owner remembered the flag.
- **Writing the results at the end of the run**: an interruption loses everything.
- **An async SQLite driver**: not in the approved stack; one small insert per trial on the
  event loop is fast compared with a model call.

## Consequences

- With WAL and the default synchronous mode, a power loss can drop the last committed trials.
  They are then pending and are run again on resume; the response cache that arrives with the
  runner makes that free in `auto` mode.
- Two processes resuming the same run at once would not duplicate rows but would pay for the
  same calls twice. The CLI runs one process per run; a lock is added if that changes.
- A `ContentRefused` trial is never retried by resume. If a provider maps a temporary condition
  to that class, the mapping is the bug.
- Changing `ModelSpec`, `Variant`, or `Request` fields changes every key. That is intended:
  such a change defines a different experiment.
