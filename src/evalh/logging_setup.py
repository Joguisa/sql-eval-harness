"""JSON logging in which secrets never reach a handler's output (ADR 0014)."""

import json
import logging
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TextIO

REDACTED = "[REDACTED]"
# Shorter values could be fragments of ordinary text or of the marker itself, so redacting them
# would either mangle logs or fail to remove the value.
MIN_SECRET_LENGTH = 16
ANTHROPIC_KEY_PATTERN = re.compile(r"sk-ant-[A-Za-z0-9_\-]+")
_MAX_DEPTH = 8
_RECORD_ATTRIBUTES = frozenset(vars(logging.LogRecord("", logging.INFO, "", 0, "", None, None))) | {
    "message",
    "asctime",
}
_TRACEBACK_FORMATTER = logging.Formatter()
_correlation_id: ContextVar[str | None] = ContextVar("evalh_correlation_id", default=None)

type JsonLike = bool | int | float | str | list[JsonLike] | dict[str, JsonLike] | None


class SecretRedactor:
    """Replaces known secret values and Anthropic key shapes with a marker."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        values = {secret for secret in secrets if secret}
        short = [value for value in values if len(value) < MIN_SECRET_LENGTH]
        if short:
            raise ValueError(
                f"secrets must have at least {MIN_SECRET_LENGTH} characters to be redacted"
            )
        self._secrets = sorted(values, key=len, reverse=True)

    def redact(self, text: str) -> str:
        """Return text with every secret and key-shaped token replaced by the marker."""
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return ANTHROPIC_KEY_PATTERN.sub(REDACTED, text)

    def sanitize(self, value: object, depth: int = 0) -> JsonLike:
        """Return a JSON-compatible copy of value with every string redacted."""
        if value is None or isinstance(value, bool | int | float):
            return value
        if isinstance(value, str):
            return self.redact(value)
        if depth >= _MAX_DEPTH:
            return self.redact(repr(value))
        if isinstance(value, Mapping):
            return {
                self.redact(str(key)): self.sanitize(item, depth + 1) for key, item in value.items()
            }
        if isinstance(value, list | tuple | set | frozenset):
            return [self.sanitize(item, depth + 1) for item in value]
        return self.redact(str(value))


class RedactingFilter(logging.Filter):
    """Redacts a record in place, so later handlers and the formatter see no secret."""

    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self._redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact the message, exception, stack, and extra fields; never drops a record."""
        record.msg = self._redactor.redact(_render_message(record))
        record.args = None
        # A handler that ran before this one may have cached the unredacted text on the record.
        if hasattr(record, "message"):
            record.message = record.msg
        if record.exc_info:
            record.exc_text = _TRACEBACK_FORMATTER.formatException(record.exc_info)
            # The exception object itself still holds the secret in its arguments.
            record.exc_info = None
        if record.exc_text:
            record.exc_text = self._redactor.redact(record.exc_text)
        if record.stack_info:
            record.stack_info = self._redactor.redact(record.stack_info)
        for name in list(vars(record)):
            if name not in _RECORD_ATTRIBUTES:
                setattr(record, name, self._redactor.sanitize(getattr(record, name)))
        return True


class JsonFormatter(logging.Formatter):
    """Formats a record as one JSON object per line, redacting the final text again."""

    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        """Return the record as a JSON line."""
        payload: dict[str, JsonLike] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": _render_message(record),
        }
        correlation_id = _correlation_id.get()
        if correlation_id is not None:
            payload["correlation_id"] = correlation_id
        for name, value in vars(record).items():
            if name not in _RECORD_ATTRIBUTES:
                payload[name] = self._redactor.sanitize(value)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        elif record.exc_text:
            payload["exception"] = record.exc_text
        if record.stack_info:
            payload["stack"] = record.stack_info
        return self._redactor.redact(json.dumps(payload, ensure_ascii=True, default=str))


class _EvalhHandler(logging.StreamHandler[TextIO]):
    pass


def configure_logging(
    *, level: int | str = logging.INFO, stream: TextIO | None = None, secrets: Iterable[str] = ()
) -> logging.Handler:
    """Send all logs to stream (stderr by default) as redacted JSON lines.

    Replaces a handler installed by an earlier call and leaves other handlers alone.
    """
    redactor = SecretRedactor(secrets)
    handler = _EvalhHandler(stream if stream is not None else sys.stderr)
    handler.addFilter(RedactingFilter(redactor))
    handler.setFormatter(JsonFormatter(redactor))
    root = logging.getLogger()
    for existing in [h for h in root.handlers if isinstance(h, _EvalhHandler)]:
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level)
    return handler


@contextmanager
def correlation_scope(correlation_id: str) -> Iterator[None]:
    """Tag every record logged inside the block, such as those of one run, with an id."""
    token = _correlation_id.set(correlation_id)
    try:
        yield
    finally:
        _correlation_id.reset(token)


def _render_message(record: logging.LogRecord) -> str:
    try:
        return record.getMessage()
    except (TypeError, ValueError):
        # A malformed format call must not crash the caller or hide its arguments from redaction.
        return f"{record.msg!r} % {record.args!r}"
