# Engineering levels

The template defines three levels per practice: 0 (minimum), 1 (light), and 2 (full). They are
heuristics, not dogma. This file declares the level sql-eval-harness applies today, says how it
is enforced, and names the condition for the next level. A level is declared only when the
repository already enforces it.

| Practice | Level | Enforced by | Justification |
|---|---|---|---|
| Clean code | 1 | `ruff` format and lint, `mypy --strict`, complexity (C901, limit 10) reported in `lint` | A public tool whose code is part of the pitch; complexity stays informational until the code base is large enough to calibrate it. |
| SOLID | 1 | `Protocol` at the boundaries: `ModelProvider` (ADR 0013) | Dependency inversion only where the harness crosses to an external system: model APIs now; the run store, the file system, and the clock as they arrive. |
| Architecture | 1 | Layers and allowed dependencies in [architecture.md](architecture.md) | Executable layer rules need `import-linter`, which is outside the approved stack; the owner accepted level 1 for M0 and M1. ADR 0021 proposes `import-linter` (level 2) after the two violations it lists are fixed. |
| Observability | 1 | JSON logs with a correlation id and mandatory secret redaction (ADR 0014) | A CLI needs no traces or health endpoints; domain metrics (cost, tokens, latency, error rate per provider) are the product itself and arrive with the runner and the reports. |
| Security | 1 | gitleaks in pre-commit and CI, CodeQL for Python and the workflows, Dependabot updates (and alerts once the owner runs `setup-repo`) | The repository is public and runs model-generated SQL from M2 on; SBOM and image scanning do not apply to a CLI that ships no image. |

## Clean code

- Names reveal intent; functions are small and have one reason to change.
- Early returns instead of deep nesting; no boolean parameters that switch behavior.
- A pure core with the input and output at the edge, so logic is tested without mocks.
- Typed, explicit errors: providers raise `ProviderError` subclasses, never sentinel values.

## SOLID

- A module has one responsibility; if its description needs "and", it is probably two.
- Extension by composition and small contracts; no deep inheritance.
- No abstraction with a single implementation unless it crosses a boundary (YAGNI).

## Observability

- `evalh.logging_setup.configure_logging` is the only way the harness configures logging. Every
  line is a JSON object with `timestamp`, `level`, `logger`, `message`, any `extra` fields, and
  `correlation_id` inside `correlation_scope`.
- Secrets and Anthropic key-shaped tokens are replaced by `[REDACTED]` in the message, the
  arguments, the exception text, the stack, and the extra fields.

## Revisiting

Raise a level when its condition is met and record the change here; a level that drops needs an
ADR.
