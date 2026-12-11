# ADR 0013: One async provider protocol with typed errors and a deterministic fake

- Status: accepted
- Date: 2026-12-10

## Context

The harness compares API models (Anthropic) and local models (Ollama) under one protocol, and
its tests and CI must never call a real API. The runner, which arrives in M1, needs to decide on
retries without knowing which provider it calls, and needs failing providers to test resume and
backoff deterministically.

## Decision

1. `evalh.providers.base.ModelProvider` is a `Protocol` with one method,
   `async complete(request: Request, spec: ModelSpec) -> Completion`. The request, the model
   specification, and the completion are frozen pydantic models in `evalh.models`, with the
   fields of the specification's data model.
2. Providers raise only subclasses of `ProviderError`: `RateLimited` (with an optional
   `retry_after_s`), `Transient` (and its subclass `ProviderTimeout`), `Fatal`, and
   `ContentRefused`. Only `RateLimited` and `Transient` are retryable.
3. `FakeProvider` answers from a mapping of question to correct response, in one of six modes:
   correct, invalid SQL, invented identifiers, timeout, transient error, and rate limit. A
   schedule per question gives the modes of successive attempts of the same call. Attempts are
   counted per exact request and specification, held by the instance, so concurrent calls get
   the same results in any order and two instances never share state.

## Alternatives

- **An abstract base class**: forces inheritance on adapters of third-party clients; a protocol
  is checked structurally by mypy.
- **Returning error values instead of raising**: every caller would have to check them; retries
  are a cross-cutting concern that the runner handles once by exception type.
- **A fake with random failures and a seed**: deterministic too, but a test could not state which
  attempt fails without reverse-engineering the seed.
- **Standard library dataclasses instead of pydantic**: no new dependency, but the specification
  already chooses pydantic for its data model, and switching in M1 would change protected tests.

## Consequences

- `pydantic` is a runtime dependency from M0.
- The fake keys answers by the last user message. When tasks render richer prompts in M2, the
  fake may need a key derived from the case; that is an additive change.
- A real provider must map every failure of its client to one of the five error classes.
