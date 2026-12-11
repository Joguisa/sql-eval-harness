# Architecture

sql-eval-harness follows ports and adapters: a core without infrastructure dependencies, and
adapters at the edge. This file lists the modules that exist today and the dependencies they may
have; it grows with each milestone.

```mermaid
flowchart LR
    models["evalh.models<br/>request, spec, completion"]
    base["evalh.providers.base<br/>ModelProvider protocol, errors"]
    fake["evalh.providers.fake_provider<br/>FakeProvider"]
    config["evalh.config<br/>Settings"]
    logging["evalh.logging_setup<br/>JSON logs, redaction"]
    plan["evalh.runner.plan<br/>plan expansion, trial keys"]
    store["evalh.runner.store<br/>SQLite run store"]
    cache["evalh.runner.cache<br/>response cache"]
    runner["evalh.runner.runner<br/>Runner, retries, resume"]
    base --> models
    fake --> base
    fake --> models
    plan --> models
    store --> models
    cache --> plan
    runner --> base
    runner --> plan
    runner --> cache
    runner -. RunStore protocol .-> store
```

| Layer | Modules | May depend on |
|---|---|---|
| Core types | `evalh.models` | pydantic only |
| Ports | `evalh.providers.base` | core types |
| Application | `evalh.runner.plan`, `evalh.runner.runner` (ADR 0017) | core types and ports; the runner uses the store through its `RunStore` protocol and logs through `evalh.logging_setup.correlation_scope` |
| Adapters | `evalh.providers.fake_provider`, `evalh.runner.store` (SQLite, ADR 0015), `evalh.runner.cache` (files, ADR 0016); later the Anthropic and Ollama providers | ports and core types; their own client libraries |
| Edge | `evalh.config`, `evalh.logging_setup`; later the CLI | anything above; nothing above depends on them |

Rules:

- Core types and ports never import an adapter, a client library, or the edge.
- Only adapters talk to the network; tests use `FakeProvider` and never a real API.
- Secrets reach the code only through `evalh.config.Settings`, and logs only through
  `evalh.logging_setup`.

These rules are documented, not yet executed; executable rules are re-evaluated at the end of
M1 (see [ENGINEERING.md](ENGINEERING.md)).
