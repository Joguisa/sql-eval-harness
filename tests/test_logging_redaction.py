import io
import json
import logging
from collections.abc import Iterator

import pytest
from hypothesis import given
from hypothesis import strategies as st

from evalh.logging_setup import (
    MIN_SECRET_LENGTH,
    REDACTED,
    SecretRedactor,
    configure_logging,
    correlation_scope,
)

# Assembled at runtime so that no secret-shaped literal sits in the repository for gitleaks.
PLANTED = "-".join(("evalh", "planted", "value", "4f9c2a7e1b"))
KEY_SHAPED = "sk" + "-ant-" + "fake" * 6
KEY_ALPHABET = st.characters(
    categories=(), whitelist_characters="abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123456789-_"
)


class Holder:
    def __init__(self, value: str) -> None:
        self.value = value

    def __repr__(self) -> str:
        return f"Holder(value={self.value!r})"

    def __str__(self) -> str:
        return f"Holder holding {self.value}"


class RecordList(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def root_logging() -> Iterator[logging.Logger]:
    root = logging.getLogger()
    level = root.level
    yield root
    # pytest swaps its own capture handlers between phases, so only the handlers a test added
    # are removed instead of restoring a snapshot.
    for handler in list(root.handlers):
        if isinstance(handler, RecordList) or type(handler).__module__ == "evalh.logging_setup":
            root.removeHandler(handler)
    root.setLevel(level)


def _raise_with_secret(value: str) -> None:
    try:
        raise KeyError(value)
    except KeyError as cause:
        raise ValueError(f"request failed with credential {value}") from cause


def _log_every_shape(logger: logging.Logger) -> int:
    logger.info("args carry %s", PLANTED)
    logger.info(f"literal carries {PLANTED}")
    logger.info("mapping args carry %(value)s", {"value": PLANTED})
    logger.warning(
        "extras carry it",
        extra={
            "credential": PLANTED,
            "nested": {"headers": [PLANTED, ("x-api-key", PLANTED)], PLANTED: 1},
            "holder": Holder(PLANTED),
        },
    )
    try:
        _raise_with_secret(PLANTED)
    except ValueError:
        logger.exception("call failed")
    logger.error("exception object as an argument: %s", ValueError(PLANTED))
    logger.info("key-shaped token %s is redacted without registration", KEY_SHAPED)
    logging.getLogger("evalh.tests.redaction.child.grandchild").info("child: %s", PLANTED)
    return 8


def test_secret_never_reaches_output_or_records(root_logging: logging.Logger) -> None:
    stream = io.StringIO()
    configure_logging(stream=stream, secrets=[PLANTED])
    recorder = RecordList()
    root_logging.addHandler(recorder)

    expected = _log_every_shape(logging.getLogger("evalh.tests.redaction"))

    output = stream.getvalue()
    lines = output.splitlines()
    assert len(lines) == expected
    events = [json.loads(line) for line in lines]
    assert all(REDACTED in line for line in lines)
    assert PLANTED not in output
    assert KEY_SHAPED not in output
    assert "ValueError" in events[4]["exception"]
    assert "KeyError" in events[4]["exception"]
    assert events[3]["nested"]["headers"][0] == REDACTED
    assert events[7]["logger"] == "evalh.tests.redaction.child.grandchild"

    assert len(recorder.records) == expected
    for record in recorder.records:
        assert record.exc_info is None
        assert PLANTED not in repr(vars(record))
        assert PLANTED not in record.getMessage()


def test_precomputed_exception_and_stack_text_are_redacted(root_logging: logging.Logger) -> None:
    stream = io.StringIO()
    handler = configure_logging(stream=stream, secrets=[PLANTED])
    record = logging.LogRecord("evalh.tests", logging.ERROR, __file__, 1, "boom", None, None)
    record.exc_text = f"Traceback: ValueError: {PLANTED}"
    record.stack_info = f"Stack (most recent call last): {PLANTED}"

    handler.handle(record)

    event = json.loads(stream.getvalue())
    assert event["exception"] == f"Traceback: ValueError: {REDACTED}"
    assert event["stack"] == f"Stack (most recent call last): {REDACTED}"
    assert PLANTED not in repr(vars(record))


def test_malformed_format_call_is_logged_redacted(root_logging: logging.Logger) -> None:
    stream = io.StringIO()
    handler = configure_logging(stream=stream, secrets=[PLANTED])
    record = logging.LogRecord(
        "evalh.tests", logging.INFO, __file__, 1, "two values %s %s", (PLANTED,), None
    )

    handler.handle(record)

    event = json.loads(stream.getvalue())
    assert event["message"] == f"'two values %s %s' % ('{REDACTED}',)"


def test_events_are_json_with_correlation_id(root_logging: logging.Logger) -> None:
    stream = io.StringIO()
    configure_logging(stream=stream)
    logger = logging.getLogger("evalh.tests.correlation")

    with correlation_scope("run-42"):
        logger.info("inside", extra={"trial": 3})
    logger.info("outside")

    inside, outside = (json.loads(line) for line in stream.getvalue().splitlines())
    assert inside["correlation_id"] == "run-42"
    assert inside["trial"] == 3
    assert inside["level"] == "INFO"
    assert inside["logger"] == "evalh.tests.correlation"
    assert "correlation_id" not in outside


def test_configure_replaces_its_own_handler_only(root_logging: logging.Logger) -> None:
    other = RecordList()
    root_logging.addHandler(other)
    first = configure_logging(stream=io.StringIO())
    second = configure_logging(stream=io.StringIO())

    assert first not in root_logging.handlers
    assert second in root_logging.handlers
    assert other in root_logging.handlers


def test_short_secrets_are_refused() -> None:
    with pytest.raises(ValueError, match="at least"):
        SecretRedactor(["x" * (MIN_SECRET_LENGTH - 1)])


@given(
    prefix=st.text(),
    suffix=st.text(),
    secret=st.text(alphabet=KEY_ALPHABET, min_size=MIN_SECRET_LENGTH, max_size=64),
)
def test_redact_removes_a_secret_anywhere(prefix: str, suffix: str, secret: str) -> None:
    redacted = SecretRedactor([secret]).redact(prefix + secret + suffix)
    assert secret not in redacted
