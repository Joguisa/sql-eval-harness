# ADR 0016: A content-addressed response cache with four modes, keyed per repetition

- Status: accepted
- Date: 2026-12-10

## Context

Any published report must be reproducible without spending credit, CI must run without a key,
and an interrupted live run must not pay twice for a call it already made. The specification
names four cache modes: `live`, `record`, `replay`, and `auto`. Repetitions exist to measure
consistency, so a cache that returned one answer to every repetition of a call would make the
consistency metric meaningless.

## Decision

1. **Key.** `evalh.runner.cache.cache_key` is the SHA-256 of the canonical JSON of the cache key
   scheme version, the full `ModelSpec`, the rendered `Request`, and the repetition index. It
   covers what is sent to the model, not the case id or the run: two cases that render the same
   request share an entry, and a later run of the same configuration reuses the entries of an
   earlier one. The repetition is part of the key, so each repetition keeps its own answer.
2. **Entries.** One JSON file per key under the cache root (`.evalcache/` by default), in a
   subdirectory named by the first two hex digits. An entry holds either a completion or the
   message of a refusal, because a refusal is a terminal outcome that replay must reproduce.
   Writes go to a temporary file in the same directory and are renamed into place, so an
   interrupted write never leaves a truncated entry. Keys that are not 64 lowercase hex digits
   are refused before they reach the file system.
3. **Modes.**

   | Mode | Reads the cache | Calls the provider | Writes the cache | Use |
   |---|---|---|---|---|
   | `live` | no | always | no | Measuring the provider as it is today |
   | `record` | no | always | yes, replacing | Producing the fixtures of a published run |
   | `replay` | yes | never | no | CI and public reproduction; a missing entry aborts the run |
   | `auto` | yes | on a miss | yes | Day-to-day work and resume after an interruption |

4. **Order.** After a call, the runner writes the cache before the store. A crash between the two
   leaves the trial pending in the store but cached, so resuming in `auto` mode costs nothing.
5. **Cost of a hit.** A trial served from the cache carries the cost its usage would have had, so
   cost-per-answer reports are the same in replay; it is marked `cache_hit` with zero attempts,
   and the budget does not count it as spending.

## Alternatives

- **Key without the repetition**: one call per distinct request, cheaper, but every repetition in
  replay would be identical and consistency would always read 100 percent.
- **Cache in the SQLite store**: one file fewer, but fixtures for publication would be tied to a
  run database; plain files per key are easy to publish, diff, and prune.
- **A replay miss that falls back to a call**: that is `auto`; `replay` must fail loudly so that
  CI and readers know the fixtures are incomplete.
- **Errors in the cache**: transient and fatal errors are not outcomes of the model and would
  freeze an outage into the fixtures.

## Consequences

- A change in the provider's behavior is invisible in `auto` for requests already cached; a
  measurement of today's behavior must use `live` or `record`.
- Entries are never invalidated by time. `evalh cache prune` (later milestone) removes entries no
  run references.
- Changing the canonical form of `ModelSpec` or `Request` changes every key and turns all
  entries into misses; bumping `CACHE_KEY_SCHEME` is the deliberate way to do that.
