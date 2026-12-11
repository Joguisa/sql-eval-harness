# ADR 0017: Bounded concurrency per provider, retries in the runner by error class

- Status: accepted
- Date: 2026-12-10

## Context

A run makes thousands of calls to providers with very different limits: an API with rate limits
and a local server that serves one request at a time. ADR 0013 makes providers raise typed
errors and leaves the retry decision to the runner. A run must also stop cleanly on Ctrl+C
without corrupting the store, and must not keep spending once a failure makes later trials
pointless.

## Decision

1. **Concurrency.** Each provider has `ProviderLimits`: a maximum number of calls in flight
   (an `asyncio.Semaphore`, default 1) and an optional requests-per-minute rate, applied as a
   minimum spacing between the starts of successive requests, retries included. A slot is held
   for the whole call, retries and their waits included, so a throttled provider gets less
   traffic rather than more. The runner starts one task per pending trial in an
   `asyncio.TaskGroup`; the semaphores, not the number of tasks, bound the load.
2. **Retries.** Only `RateLimited` and `Transient` (and its subclass `ProviderTimeout`) are
   retried, with tenacity: at most `max_attempts` attempts (default 5), waiting
   `min(max_delay_s, base_delay_s * 2^(n-1))` times a uniform random factor (full jitter), and at
   least the provider's `retry_after_s` when it gives one. Providers must not retry on their own
   (the Anthropic SDK's retries are turned off), so attempts are counted once and recorded on the
   trial. Sleep, clock, and jitter are injected, so tests run without waiting.
3. **Outcomes.**
   - Completion or `ContentRefused`: recorded at once (ADR 0015).
   - Retries exhausted: logged, nothing recorded; the trial is pending and the run ends
     `incomplete`. Other trials continue.
   - `Fatal`, any other provider exception, or a miss in `replay` mode: the run aborts. The task
     group cancels every other trial in flight, none of them leaves a row, and the run ends
     `aborted` with the reason.
4. **Interruption.** `asyncio.run` turns Ctrl+C into the cancellation of the main task. The
   runner marks the run `aborted` in a `finally` block and lets the cancellation propagate.
   Store writes are single synchronous statements between awaits, so a cancellation never
   interrupts one.

## Alternatives

- **Retries inside each provider**: every adapter would reimplement backoff, and the runner could
  not see attempts or honor one policy across providers.
- **The Anthropic SDK's built-in retries**: they would multiply with the runner's and hide the
  attempt count; the SDK is configured with `max_retries=0`.
- **A worker pool reading from a queue**: equivalent bounding, more code; a semaphore per
  provider expresses the limit directly.
- **A token bucket**: allows bursts, which a strict spacing avoids; the difference matters little
  at the rates involved and spacing is simpler to test.
- **Skipping a trial with a fatal error and continuing**: in a benchmark, a fatal error is a
  misconfiguration; continuing would spend money on a run that must be redone.

## Consequences

- The rate limiter is per process and per provider name; two runs in parallel against one API
  share no limit.
- A trial that keeps failing transiently never gets a row; repeated resumes are the remedy, and
  the run status shows that the run is incomplete.
- Calls cancelled in flight may still be billed by the provider. The budget (next ADR) reserves
  their cost before the call, so the cap still holds.
