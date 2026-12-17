"""Runs generated SQL on a private read-only copy of a database (ADRs 0025, 0026)."""

import hashlib
import shutil
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from evalh.execution.policy import ALLOWED_FUNCTIONS, ExecutionLimits
from evalh.execution.ports import Execution, ExecutionStatus, QueryResult

PROGRESS_INTERVAL = 1_000
_SETUP_PRAGMAS = (
    "PRAGMA query_only = ON",
    "PRAGMA trusted_schema = OFF",
    "PRAGMA temp_store = FILE",
)
_ALLOWED_SCHEMA_OBJECTS = frozenset({"table", "index"})


class SandboxError(Exception):
    """The database cannot be used as a sandbox; raised before any generated SQL runs."""


class _Guard:
    """Per-query authorizer and deadline, remembering why the statement was stopped."""

    def __init__(self, tables: frozenset[str], deadline: float, clock: Callable[[], float]):
        self._tables = tables
        self._deadline = deadline
        self._clock = clock
        self.denied: str | None = None
        self.timed_out = False

    def authorize(
        self,
        action: int,
        first: str | None,
        second: str | None,
        schema: str | None,
        _source: str | None,
    ) -> int:
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if self._may_read(action, first, second, schema) or self._may_call(action, second):
            return sqlite3.SQLITE_OK
        if self.denied is None:
            self.denied = f"action {action} ({first}, {second}, {schema})"
        return sqlite3.SQLITE_DENY

    def _may_read(
        self, action: int, table: str | None, column: str | None, schema: str | None
    ) -> bool:
        if action != sqlite3.SQLITE_READ or table is None or schema not in ("main", None):
            return False
        name = table.lower()
        # count(*) reads its source with an empty column name, and that source can be a CTE,
        # which is not a table. Such a read exposes a row count, never a value.
        return name in self._tables or (column == "" and not name.startswith("sqlite_"))

    @staticmethod
    def _may_call(action: int, function: str | None) -> bool:
        return (
            action == sqlite3.SQLITE_FUNCTION
            and function is not None
            and function.lower() in ALLOWED_FUNCTIONS
        )

    def progress(self) -> int:
        if self._clock() > self._deadline:
            self.timed_out = True
            return 1
        return 0


class SqliteSandbox:
    """A `QueryRunner` over one database file that no query can change."""

    def __init__(
        self,
        database: Path,
        limits: ExecutionLimits,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._uri = f"{database.resolve().as_uri()}?mode=ro&immutable=1"
        self._limits = limits
        self._clock = clock
        self._tables = self._read_tables()

    @classmethod
    def from_copy(cls, source: Path, directory: Path, limits: ExecutionLimits) -> "SqliteSandbox":
        """Copy source into directory, check the copy, and open a sandbox on the copy."""
        directory.mkdir(parents=True, exist_ok=True)
        copy = directory / source.name
        if copy.resolve() == source.resolve():
            raise SandboxError("the copy must not be the source itself")
        shutil.copyfile(source, copy)
        if file_sha256(copy) != file_sha256(source):
            raise SandboxError(f"the copy of {source.name} differs from its source")
        return cls(copy, limits)

    @property
    def tables(self) -> frozenset[str]:
        """The lowercase names of the tables queries may read."""
        return self._tables

    def run(self, sql: str) -> Execution:
        """Run sql under the authorizer, the deadline, and the limits; never raises for it."""
        started = self._clock()
        guard = _Guard(self._tables, started + self._limits.timeout_s, self._clock)
        connection = self._connect()
        try:
            self._arm(connection, guard)
            cursor = connection.execute(sql)
            rows = cursor.fetchmany(self._limits.max_rows + 1)
            columns = tuple(column[0] for column in cursor.description or ())
        except (sqlite3.Error, sqlite3.Warning) as error:
            return self._failure(error, guard, self._clock() - started)
        finally:
            connection.close()
        truncated = len(rows) > self._limits.max_rows
        result = QueryResult(
            columns=columns,
            rows=tuple(tuple(row) for row in rows[: self._limits.max_rows]),
            truncated=truncated,
        )
        return Execution(ExecutionStatus.OK, result, elapsed_s=self._clock() - started)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._uri, uri=True, autocommit=True)

    def _read_tables(self) -> frozenset[str]:
        connection = self._connect()
        try:
            objects: list[tuple[str, str, str | None]] = connection.execute(
                "SELECT type, name, sql FROM sqlite_master"
            ).fetchall()
        except sqlite3.Error as error:
            raise SandboxError(f"cannot read the schema: {error}") from error
        finally:
            connection.close()
        unexpected = sorted(
            f"{kind} {name}"
            for kind, name, sql in objects
            if kind not in _ALLOWED_SCHEMA_OBJECTS or _is_virtual(sql)
        )
        if unexpected:
            raise SandboxError(
                f"only tables and indexes are allowed, found: {', '.join(unexpected)}"
            )
        return frozenset(
            name.lower()
            for kind, name, _ in objects
            if kind == "table" and not name.lower().startswith("sqlite_")
        )

    def _arm(self, connection: sqlite3.Connection, guard: _Guard) -> None:
        for pragma in _SETUP_PRAGMAS:
            connection.execute(pragma)
        limits = self._limits
        for category, value in (
            (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
            (sqlite3.SQLITE_LIMIT_LENGTH, limits.max_value_bytes),
            (sqlite3.SQLITE_LIMIT_SQL_LENGTH, limits.max_sql_bytes),
            (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, limits.max_compound_selects),
            (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, limits.max_expression_depth),
            (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, limits.max_like_pattern_bytes),
            (sqlite3.SQLITE_LIMIT_COLUMN, limits.max_columns),
        ):
            connection.setlimit(category, value)
        connection.set_authorizer(guard.authorize)
        connection.set_progress_handler(guard.progress, PROGRESS_INTERVAL)

    @staticmethod
    def _failure(error: Exception, guard: _Guard, elapsed_s: float) -> Execution:
        if guard.timed_out:
            status, detail = ExecutionStatus.TIMEOUT, "deadline passed"
        elif guard.denied is not None:
            status, detail = ExecutionStatus.REJECTED, f"not authorized: {guard.denied}"
        else:
            status, detail = ExecutionStatus.ERROR, str(error)
        return Execution(status, detail=detail, elapsed_s=elapsed_s)


def _is_virtual(sql: str | None) -> bool:
    return sql is not None and sql.lstrip().upper().startswith("CREATE VIRTUAL")


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of a file, read in blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
