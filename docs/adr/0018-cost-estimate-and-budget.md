# ADR 0018: Costs from a dated pricing file, estimated before the run, capped during it

- Status: accepted
- Date: 2026-12-10

## Context

No live run may start without an estimate and a spending cap (CLAUDE.md, project rule 4). The
cost of a call is only known after it returns, its output length is unknown in advance, and calls
run concurrently, so a cap checked only against settled costs can be overshot by the calls in
flight. Prices change, so every cost must be traceable to a dated price. The estimate must work
offline without a key; the owner allowed the free `count_tokens` endpoint as an opt-in.

## Decision

1. **Pricing file.** `pricing.yaml` lists, per `provider/model`, the input and output price per
   million tokens, the cache read multiplier, optional long-context prices (Claude Haiku 5.5
   above 100,000 prompt tokens), and the date and source of each price. Shared multipliers
   (cache writes at 1.25x for 5 minutes and 2x for 1 hour, batch at 0.5x) are kept in the file
   with their own date and source. Cache writes are priced at the 5-minute rate until usage
   records the TTL. Providers listed in `free_providers` (Ollama, the fake) cost nothing; any
   other model without a price is an error, never zero. The pricing version recorded in the
   manifest is a hash of the file with normalized line endings. A model whose price is missing
   or older than `max_age_days` is reported so the CLI can warn and ask for confirmation.
2. **YAML.** Parsed only in `evalh.yaml_loading` with `yaml.safe_load`, then validated by
   pydantic models that reject unknown keys. Ruff rule S506 fails on any unsafe `yaml.load`, and
   a test shows that a tag constructing a Python object is refused.
3. **Token counting.** A `TokenCounter` protocol, separate from `ModelProvider` (ADR 0013). The
   default `ApproximateTokenCounter` is offline and meant to overestimate: 2.5 characters per
   token plus 16 tokens per request and 8 per message, against roughly 3 to 4 characters per
   token for English with Claude's current tokenizer. The Anthropic adapter can count with
   `messages.count_tokens` when a key is present; the documentation states that the endpoint is
   free, has its own rate limits (5,000 to 20,000 requests per minute by tier, independent of
   message creation), and returns an estimate that "might differ by a small amount". The
   estimator counts each distinct request once per model.
4. **Estimate.** For every trial that would call a provider (recorded trials and, in modes that
   read the cache, cached ones are skipped), the input count plus an assumed output length
   (`estimate.expected_output_tokens`, default 256, capped at `max_tokens`) gives the
   **expected cost**; the input count plus `max_tokens` gives the **upper bound**. Both are
   reported per model.
5. **Margin.** With input counted by the provider's own counter, the expected cost is accepted
   within **plus or minus 25 percent** of the real cost (`EXPECTED_COST_MARGIN`) when the mean
   output length is near the assumption; the test against a fake run with uneven answer lengths
   is off by 9 percent. The real cost never exceeds the upper bound when the input count is
   exact or an overestimate. Output length is the main source of error, and reasoning tokens
   count as output on models that always think, which is why the hard guarantee is the bound.
6. **Gate before the run.** `budget.max_usd_run` is mandatory in every experiment file. A run is
   refused when the expected cost times `estimate.safety_factor` (default 1.5) exceeds the cap;
   the owner raises the cap or shrinks the plan, there is no override.
7. **Cap during the run.** Before each call, inside its concurrency slot, the runner reserves the
   trial's upper bound: approximate input times the safety factor plus `max_tokens` of output.
   A call starts only if settled spending plus open reservations plus its own bound fit the cap.
   On return the reservation is replaced by the real cost; a retryable failure releases it
   (failed attempts are not billed); a refusal or a call cancelled in flight keeps it as spent,
   since its usage is unknown. Once one reservation is refused, all later ones are, the calls in
   flight finish, and the run ends `aborted` with the reason. The cap of a resumed run is
   `max_usd_run` minus what the run already spent; with `max_usd_day`, the smaller of that and
   the daily cap minus the spending of all runs since midnight UTC. Spending counts calls
   actually made, never cache hits.

## Alternatives

- **Abort at the cap and cancel calls in flight**: cancelled calls may still be billed, so the cap
  would hold only on paper; reserving first makes it hold by construction.
- **Expected cost as the runtime reservation**: lets concurrent calls overshoot when outputs run
  long.
- **Always calling `count_tokens`**: exact input, but the estimate would need a key and network,
  which the owner ruled out as the default.
- **A third-party tokenizer**: not Claude's tokenizer, and a dependency outside the stack.
- **A confirmation prompt to exceed the cap**: a cap that can be waved through is not a cap.

## Consequences

- Reservations are conservative: with a large `max_tokens` and a small cap, the runner stops
  earlier than the real spending would require. Lowering `max_tokens` or raising the cap fixes
  it.
- A refusal is recorded with zero cost while the runtime budget counts its reservation; daily
  spending computed from the store can therefore undercount refusals slightly.
- The offline margin is an assumption until measured: the ratio of the approximate input count
  to the real usage of a live smoke run should calibrate the constant. Nothing records that
  ratio yet; [issue #11](https://github.com/Joguisa/sql-eval-harness/issues/11) tracks it.
- `types-PyYAML` is not in the approved stack, so the import carries a justified
  `type: ignore`; adding the stubs later removes it.
