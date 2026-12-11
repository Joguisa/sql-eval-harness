# ADR 0014: JSON logs redacted by a filter on the handler the harness installs

- Status: accepted
- Date: 2026-12-10

## Context

The harness holds an Anthropic API key, and the specification requires that no key is ever
written, printed, or logged. A secret reaches a log record in many ways: the message, its `%`
arguments, `extra` fields (nested or as objects whose `str` contains it), the text of an
exception and of its cause, and the stack. Engineering level 1 for observability also asks for
structured logs with a correlation id.

## Decision

`evalh.logging_setup.configure_logging` installs one stream handler on the root logger that
writes one JSON object per line:

1. A `RedactingFilter` on that handler rewrites each record in place before formatting: it
   renders the message and drops the arguments, renders the exception into `exc_text` and drops
   `exc_info` (the exception object still holds the secret), and replaces every extra field with
   a JSON-compatible, redacted copy. It also overwrites a `message` that an earlier handler
   cached on the record.
2. Redaction replaces the configured secret values (from `Settings.secret_values()`) and any
   Anthropic key-shaped token (`sk-ant-...`), even if not configured, with `[REDACTED]`. Secrets
   shorter than 16 characters are refused, because shorter values could be fragments of ordinary
   text or of the marker.
3. The JSON formatter redacts the final line again as a backstop.
4. `correlation_scope(id)` adds a `correlation_id` field to every record logged inside it, through
   a context variable, so that the runner can tag the records of one run.

## Alternatives

- **A filter on a logger**: logger filters do not apply to records propagated from child
  loggers, so most records would bypass it.
- **Redaction only in the formatter**: the output is safe, but the record that other handlers
  receive still carries the secret.
- **A custom `LogRecord` factory or logger class**: `extra` fields are attached after the factory
  runs, and loggers created before configuration keep the old class.
- **A structured logging library**: a new dependency outside the approved stack for what the
  standard library already provides.

## Consequences

- The guarantee covers the handler that `configure_logging` installs and handlers that run after
  it. A handler that runs earlier sees the original record; tests show this with pytest's own
  log capture.
- Redacted exceptions lose their objects; handlers that run later get only the rendered text.
- Logging a value that is neither a secret nor key-shaped, such as a key fragment, is not caught;
  CLAUDE.md forbids logging settings objects, request headers, and client configuration.
