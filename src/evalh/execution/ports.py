"""The outcome of running one generated query, and the port every query runner implements."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

type SqlValue = int | float | str | bytes | None


class ExecutionStatus(StrEnum):
    """How a query ended (ADR 0026)."""

    OK = "ok"
    SYNTAX_ERROR = "syntax_error"
    REJECTED = "rejected"
    TIMEOUT = "timeout"
    ERROR = "error"


# Dataclasses rather than pydantic models: a result can hold ten thousand rows, and validating
# each value again would cost more than the query.
@dataclass(frozen=True, slots=True)
class QueryResult:
    """The rows a query returned, at most the row limit, and whether more were cut."""

    columns: tuple[str, ...]
    rows: tuple[tuple[SqlValue, ...], ...]
    truncated: bool


@dataclass(frozen=True, slots=True)
class Execution:
    """The outcome of one query: a result when the status is `ok`, otherwise a reason."""

    status: ExecutionStatus
    result: QueryResult | None = None
    detail: str = ""
    elapsed_s: float = 0.0

    def __post_init__(self) -> None:
        if (self.status is ExecutionStatus.OK) != (self.result is not None):
            raise ValueError("an execution has a result exactly when its status is ok")


class QueryRunner(Protocol):
    """Runs one query against a database, never raising for anything the query does."""

    def run(self, sql: str) -> Execution:
        """Return the outcome of running sql."""
        ...
