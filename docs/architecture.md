# Architecture

sql-eval-harness follows ports and adapters: a core without infrastructure dependencies, and
adapters at the edge. This file lists the modules that exist today and the dependencies they may
have; it grows with each milestone.

```mermaid
flowchart LR
    models["evalh.models<br/>request, spec, completion"]
    base["evalh.providers.base<br/>ModelProvider protocol, errors"]
    fake["evalh.providers.fake_provider<br/>FakeProvider"]
    anthropic["evalh.providers.anthropic_provider<br/>AnthropicProvider"]
    config["evalh.config<br/>Settings"]
    logging["evalh.logging_setup<br/>JSON logs, redaction"]
    plan["evalh.runner.plan<br/>plan expansion, trial keys"]
    ports["evalh.runner.ports<br/>RunStore, ResponseStore, cache key"]
    store["evalh.runner.store<br/>SQLite run store"]
    cache["evalh.runner.cache<br/>response cache"]
    runner["evalh.runner.runner<br/>Runner, retries, resume"]
    estimate["evalh.runner.estimate, budget<br/>estimate, spending cap"]
    pricing["evalh.pricing<br/>pricing.yaml"]
    cli["evalh.cli<br/>evalh estimate, evalh run"]
    xports["evalh.execution.ports, policy<br/>QueryRunner, limits, allowlist"]
    validator["evalh.execution.validator<br/>sqlglot allowlist walk"]
    executor["evalh.execution.executor<br/>GuardedExecutor"]
    sandbox["evalh.execution.sandbox<br/>read-only SQLite sandbox"]
    base --> models
    fake --> base
    fake --> models
    anthropic --> base
    anthropic --> models
    plan --> models
    ports --> models
    ports --> plan
    store --> ports
    cache --> ports
    runner --> base
    runner --> plan
    runner --> ports
    runner --> estimate
    estimate --> plan
    pricing --> models
    config --> runner
    config --> cache
    cli --> config
    cli --> runner
    cli --> store
    cli --> anthropic
    cli --> fake
    validator --> xports
    executor --> validator
    executor --> xports
    sandbox --> xports
    sandbox --> validator
```

| Layer | Modules | May depend on |
|---|---|---|
| Core types | `evalh.models` | pydantic only |
| Ports | `evalh.providers.base` | core types |
| Application | `evalh.runner.plan`, `evalh.runner.runner` (ADR 0017), `evalh.runner.ports` (ADR 0022), `evalh.runner.estimate` and `evalh.runner.budget` (ADR 0018), `evalh.execution.ports`, `evalh.execution.policy`, `evalh.execution.validator` (sqlglot, ADR 0024), and `evalh.execution.executor` | core types and ports; the runner reaches the store and the cache only through the `RunStore` and `ResponseStore` protocols of `evalh.runner.ports` and logs through `evalh.logging_setup.correlation_scope` |
| Adapters | `evalh.providers.fake_provider`, `evalh.runner.store` (SQLite, ADR 0015), `evalh.runner.cache` (files, ADR 0016), `evalh.providers.anthropic_provider` (ADR 0019), `evalh.execution.sandbox` (SQLite, ADRs 0025 and 0026); later the Ollama provider | ports and core types; their own client libraries; the sandbox also uses the validator's parser to learn which CTEs a statement declares |
| Edge | `evalh.config` (settings and experiment files), `evalh.pricing` (`pricing.yaml`), `evalh.yaml_loading` (safe YAML only), `evalh.suite` (case files), `evalh.manifest`, and above them `evalh.cli` (ADR 0020) | anything above; nothing above depends on them |
| Shared utility | `evalh.logging_setup` (ADR 0014) | the standard library only; every layer may import it |

Rules:

- Core types and ports never import an adapter, a client library, or the edge.
- Only adapters talk to the network; tests use `FakeProvider` and never a real API.
- Generated SQL reaches a database only through `GuardedExecutor`, and only
  `evalh.execution.sandbox` opens a database for it. Only `evalh.cli`, the composition root,
  may import the sandbox; every other module receives it as a `QueryRunner`.
- Secrets reach the code only through `evalh.config.Settings`, and logs only through
  `evalh.logging_setup`.

`uv run just imports` checks these rules with `import-linter`, and `uv run just check` and CI
run it (ADR 0021). The contracts live in `[tool.importlinter]` in `pyproject.toml`: the layers
of the table, the independence of the provider adapters, a ban on `anthropic`, `httpx2`,
`sqlite3`, and `yaml` in core types, ports, and the application, and a `protected` contract
that lets only `evalh.cli` import `evalh.execution.sandbox`. A new module is checked by the
layers only once it is added to a layer of the contract; the `protected` contract covers every
module without changes.
