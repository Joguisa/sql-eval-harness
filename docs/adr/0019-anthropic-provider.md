# ADR 0019: The Anthropic adapter on the official SDK, with an explicit key and no SDK retries

- Status: accepted
- Date: 2026-12-10

## Context

The harness must call Claude without ever billing a credential it was not given: Claude Code
reads `ANTHROPIC_API_KEY`, and the SDK resolves credentials from that variable, from
`ANTHROPIC_AUTH_TOKEN`, from profiles on disk, and from federation variables. Tests and CI must
never reach the network. The runner retries by error class (ADR 0017), and every failure must
become one of the classes of ADR 0013. The current SDK (`anthropic` 2.x, on `httpx2`) sends API
version 2026-10-21, which rejects `temperature`, `top_p`, and `top_k` on every model.

## Decision

1. **Credentials.** `AnthropicProvider` takes the key as a `SecretStr` from
   `Settings.anthropic_api_key` (`EVALH_ANTHROPIC_API_KEY`) and refuses to start without one. It
   passes `api_key` and `base_url` explicitly; the SDK then consults no credential variable and
   no profile, and `ANTHROPIC_BASE_URL` cannot redirect calls. The SDK always merges
   `ANTHROPIC_CUSTOM_HEADERS` into requests, after the credential headers, and no argument turns
   that off; the adapter refuses to start while that variable is set.
2. **No SDK retries.** The client is built with `max_retries=0`, so each runner attempt is one
   HTTP request and the attempt count recorded on the trial is exact.
3. **Error mapping.** `RateLimitError` becomes `RateLimited` with the delay from `retry-after-ms`
   or `retry-after`; client timeouts and HTTP 408 become `ProviderTimeout`; connection errors
   and HTTP 5xx (529 overloaded included) become `Transient`; every other SDK error (400, 401,
   403, 404, 413, 422, credentials) becomes `Fatal`, which aborts the run (ADR 0015). A
   `refusal` stop reason becomes `ContentRefused` with its category. Messages name the status
   and the error class only, never the request.
4. **Request mapping.** Model, `max_tokens`, system prompt, and messages are sent as given.
   `ModelSpec.params` accepts only `effort` (`low` to `max`, sent as `output_config.effort`)
   and `thinking` (`adaptive` or `disabled`); anything else, a nonzero temperature, structured
   output, or a cache prefix fails as `Fatal` before any call. A temperature of zero is the
   harness default and means the API's own sampling, which is recorded with the model version.
5. **Response mapping.** The text is the concatenation of text blocks; usage is taken exactly
   as reported, cache reads and writes included; the full message is kept in `raw`, and the
   message id and served model in `provider_meta`. Latency is wall-clock around the call;
   time to first token stays empty until streaming is used.
6. **Token counting.** The same class implements `TokenCounter` with `messages.count_tokens`,
   used only when the owner opts in and a key is present (ADR 0018).
7. **Tests.** The SDK is given an `httpx2.AsyncClient` over a `MockTransport`, so tests check
   the exact HTTP request (headers, body, path) and every error status without a network. A
   test plants a fake key, turns on debug logging for the SDK and `httpx2`, and checks that the
   key appears in the request but in no log line.

## Alternatives

- **Raw HTTP with `httpx`**: no SDK dependency, but the official SDK is the approved client and
  keeps the request and response types current.
- **Recorded cassettes of real responses**: recording needs a live call by the agent, which is
  not allowed; a mock transport with documented response shapes covers the mapping, and the
  owner's live smoke test checks it against the real API.
- **Letting the SDK retry**: its policy would multiply with the runner's (ADR 0017).
- **Mapping 400 to a per-trial error**: in this harness a malformed request is a configuration
  problem, not a property of one case.

## Consequences

- `temperature` cannot be set for Anthropic models; reproducibility rests on repetitions and on
  the model version recorded in the manifest, not on greedy sampling.
- Structured output (M2) and prompt caching (M4) need this adapter extended; until then they
  fail fast instead of being silently ignored.
- Models that always think (Claude Opus 5.5, Claude Haiku 5.5 by default) spend part of
  `max_tokens` on reasoning; the estimate's upper bound already assumes the full `max_tokens`.
- The adapter and its tests import `httpx2` directly (the transport, the response type, and its
  errors), so `httpx2` is a declared dependency, not only a transitive one. Its range starts at
  the locked version and keeps the `<3` bound of `anthropic`, so the two cannot conflict.
