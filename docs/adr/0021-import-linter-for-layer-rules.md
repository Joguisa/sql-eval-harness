# ADR 0021: Check the layer rules with import-linter

- Status: accepted
- Date: 2026-12-17 (proposed 2026-12-10)

## Context

[architecture.md](../architecture.md) documents layers and the dependencies each may have, but
nothing checks them: engineering level 1 in [ENGINEERING.md](../ENGINEERING.md). The owner
deferred executable rules to the end of M1 because `import-linter` is not on the approved
dependency list. M1 added the runner, the store, the cache, the Anthropic adapter, and the CLI,
so the graph is now large enough for a rule to break unnoticed.

Reading the imports at the end of M1 shows that the documented rules are already broken in two
places:

- `evalh.runner.runner` (application) imports `RunStatus` and `StoreError` from
  `evalh.runner.store` (adapter); it uses the store itself only through its `RunStore`
  protocol.
- `evalh.runner.runner` imports `ResponseCache` from `evalh.runner.cache` (adapter) along with
  the pure `CacheMode`, `CachedOutcome`, and `cache_key`.

Nothing else crosses a layer boundary. `evalh.config` (edge) imports the runner, as documented.

## Decision

The owner approved the dependency:

1. Add `import-linter` as a development dependency, run `lint-imports` in `uv run just check`
   (the `imports` recipe) and therefore in CI, and keep its contracts in `pyproject.toml`.
2. Start with these contracts:
   - **Layers**, from top to bottom: `evalh.cli`, then the rest of the edge (`evalh.config`,
     `evalh.pricing`, `evalh.suite`, `evalh.manifest`, `evalh.yaml_loading`), then the adapters
     (`evalh.providers.anthropic_provider`, `evalh.providers.fake_provider`,
     `evalh.runner.store`, `evalh.runner.cache`), then the application (`evalh.runner.runner`,
     `evalh.runner.budget`, `evalh.runner.estimate`, `evalh.runner.plan`,
     `evalh.runner.ports`), then the port (`evalh.providers.base`), then `evalh.models`. The
     modules of one layer may import each other.
   - **Independence**: the provider adapters do not import each other.
   - **Forbidden**: `evalh.models`, `evalh.providers.base`, and the application modules do not
     import `anthropic`, `httpx2`, `sqlite3`, or `yaml`. `include_external_packages` is on,
     because without it the contract would pass without checking anything. `httpx2` is the
     HTTP client the locked `anthropic` 2.20.0 depends on; `httpx` is not installed.
3. Before the contracts are turned on, move the two violations behind ports, in a separate
   refactoring pull request: `RunStatus` and `StoreError` go next to the `RunStore` protocol,
   and the runner receives the cache through a small `ResponseStore` protocol. Done in
   [ADR 0022](0022-ports-for-the-run-store-and-the-response-cache.md), which added
   `evalh.runner.ports` to the application layer. Ignoring them in
   the contract instead would hide exactly the drift the tool exists to catch.
4. `evalh.logging_setup` stays a shared utility that every layer may import, as documented, so
   it is in no layer.

## Alternatives

- **Stay at level 1**: no dependency, but the two violations above show that review alone does
  not keep the layers apart.
- **A test that walks `ast` imports**: no dependency, but it reimplements layer, independence,
  and forbidden contracts, and their error messages, with less coverage of edge cases such as
  imports inside functions.
- **Contracts with `ignore_imports` for the two violations**: faster, but it accepts the current
  drift as the baseline.

## Consequences

- The architecture rule moves to level 2 in ENGINEERING.md, and new modules must be placed in a
  layer of the contract when they are added; a module in no layer is not checked.
- `types-PyYAML` was approved with it, so `evalh.yaml_loading` no longer needs the
  `type: ignore` that ADR 0018 recorded.
- Revisit when the package is split into subpackages per layer, which would make the layers
  visible in the module names themselves.
