# ADR 0022: Own the run store and response cache contracts in the application layer

- Status: accepted
- Date: 2026-12-11

## Context

[ADR 0021](0021-import-linter-for-layer-rules.md) found two places where the runner, an
application module, imported from adapter modules: `RunStatus` and `StoreError` from
`evalh.runner.store`, and `ResponseCache` from `evalh.runner.cache`. Reading the imports again
showed a third part of the same problem: `CacheMode`, `CachedOutcome`, and `cache_key` are pure
types and a pure function, but they lived in the adapter module, so moving only `ResponseCache`
behind a protocol would have left the runner importing the cache module.

## Decision

A new module, `evalh.runner.ports`, belongs to the application layer and owns everything the
runner needs to know about persistence and caching:

- the `RunStore` protocol, moved from `evalh.runner.runner`, with `RunStatus` and `StoreError`;
- a new `ResponseStore` protocol (`get` and `put`), which the runner receives instead of the
  concrete `ResponseCache`;
- `CacheMode`, `CachedOutcome`, `cache_key`, and `CACHE_KEY_SCHEME`.

The adapters import from `ports`: `SqliteRunStore` keeps raising `StoreError`, and `ResponseCache`
implements `ResponseStore`. The runner imports no adapter. `CacheError` stays in
`evalh.runner.cache`, because only the adapter raises it and the runner does not catch it.

Behavior, file formats, and cache keys do not change.

## Alternatives

- **Put the protocols and types in `evalh.runner.runner`**: the adapters would import the runner
  module, which is allowed by the layers, but the runner would grow and every adapter would load
  the retry and concurrency code to get an enum.
- **Move the pure types into `evalh.runner.plan`**: `cache_key` already depends on plan, but a
  cache mode and a store status are not part of expanding a plan, so the module would gain a
  second reason to change.
- **Leave the types in the adapters and ignore the imports in the contract**: rejected in ADR
  0021, because it accepts the current drift as the baseline.

## Consequences

- The runner depends only on core types, ports, and other application modules, as
  [architecture.md](../architecture.md) documents.
- `evalh.runner.store` and `evalh.runner.cache` still export `RunStatus`, `StoreError`,
  `CacheMode`, `CachedOutcome`, and `cache_key` through `__all__`. The re-exports exist only
  because the existing tests import those names from the adapter modules and the tests are
  protected. They are not part of the design.
- Follow-up debt, tracked in [issue #10](https://github.com/Joguisa/sql-eval-harness/issues/10):
  remove the re-exports and import the moved names from `evalh.runner.ports` in the tests and in
  `evalh.cli` and `evalh.config`, which still use the adapter modules, in a pull request whose
  "Test changes" section states that only import lines changed in the tests. Until then new code
  must import from `ports`, not from the adapters.
