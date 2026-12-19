"""Runs generated SQL on a private read-only copy of a database (ADRs 0025, 0026)."""

import hashlib
import shutil
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from evalh.execution.policy import ALLOWED_FUNCTIONS, ExecutionLimits
from evalh.execution.ports import Execution, ExecutionStatus, QueryResult, SqlValue
from evalh.execution.validator import declared_cte_names

PROGRESS_INTERVAL = 1_000
# The oldest SQLite the attack battery runs on in CI (ADR 0026).
MIN_SQLITE_VERSION = (3, 45, 0)
_SETUP_PRAGMAS = (
    "PRAGMA query_only = ON",
    "PRAGMA trusted_schema = OFF",
    "PRAGMA temp_store = FILE",
)
_ALLOWED_SCHEMA_OBJECTS = frozenset({"table", "index"})
# Numbers and NULL are counted at the size SQLite stores them with, at most.
_SCALAR_BYTES = 8


@dataclass(frozen=True, slots=True)
class _Catalog:
    tables: frozenset[str]
    modules: frozenset[str]


class SandboxError(Exception):
    """The database cannot be used as a sandbox; raised before any generated SQL runs."""


class _Guard:
    """Per-query authorizer and deadline, remembering why the statement was stopped."""

    def __init__(
        self, catalog: _Catalog, sql: str, deadline: float, clock: Callable[[], float]
    ) -> None:
        self._catalog = catalog
        self._sql = sql
        self._ctes: frozenset[str] | None = None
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
        # The authorizer is the only callback SQLite makes while it prepares a statement, and a
        # chain of CTEs can make preparing take hours; the deadline must hold there as well.
        if self._past_deadline():
            return sqlite3.SQLITE_DENY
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
        if name in self._catalog.tables:
            return True
        # count(*) reads its source with an empty column name. When SQLite cannot flatten a CTE
        # (recursive, DISTINCT, LIMIT, MATERIALIZED), that source is the CTE itself. Such a read
        # exposes a row count, never a value, and is allowed only for a CTE the statement
        # declares, never for the catalog or a virtual table module such as json_each.
        return (
            column == ""
            and not name.startswith("sqlite_")
            and name not in self._catalog.modules
            and name in self._declared_ctes()
        )

    def _declared_ctes(self) -> frozenset[str]:
        # Parsed only when such a read appears, which few queries cause.
        if self._ctes is None:
            self._ctes = declared_cte_names(self._sql)
        return self._ctes

    @staticmethod
    def _may_call(action: int, function: str | None) -> bool:
        return (
            action == sqlite3.SQLITE_FUNCTION
            and function is not None
            and function.lower() in ALLOWED_FUNCTIONS
        )

    def progress(self) -> int:
        return 1 if self._past_deadline() else 0

    def _past_deadline(self) -> bool:
        if self._clock() > self._deadline:
            self.timed_out = True
        return self.timed_out


class SqliteSandbox:
    """A `QueryRunner` over one database file that no query can change."""

    def __init__(
        self,
        database: Path,
        limits: ExecutionLimits,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if sqlite3.sqlite_version_info < MIN_SQLITE_VERSION:
            raise SandboxError(
                f"SQLite {sqlite3.sqlite_version} is older than the oldest supported version, "
                + ".".join(map(str, MIN_SQLITE_VERSION))
            )
        self._uri = f"{database.resolve().as_uri()}?mode=ro&immutable=1"
        self._limits = limits
        self._clock = clock
        self._catalog = self._read_catalog()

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
        return self._catalog.tables

    def run(self, sql: str) -> Execution:
        """Run sql under the authorizer, the deadline, and the limits; never raises for it."""
        started = self._clock()
        if not _is_utf8(sql):
            return Execution(ExecutionStatus.ERROR, detail="the query is not valid UTF-8 text")
        guard = _Guard(self._catalog, sql, started + self._limits.timeout_s, self._clock)
        try:
            connection = self._connect()
        except sqlite3.Error as error:
            return Execution(ExecutionStatus.ERROR, detail=f"cannot open the database: {error}")
        try:
            self._arm(connection, guard)
            cursor = connection.execute(sql)
            columns = tuple(column[0] for column in cursor.description or ())
            result = self._fetch(cursor, columns)
        except (sqlite3.Error, sqlite3.Warning) as error:
            return self._failure(error, guard, self._clock() - started)
        except MemoryError:
            # sqlite3 raises MemoryError when SQLite cannot allocate, as at the heap cap.
            elapsed = self._clock() - started
            return Execution(ExecutionStatus.ERROR, detail="out of memory", elapsed_s=elapsed)
        finally:
            connection.close()
        return Execution(ExecutionStatus.OK, result, elapsed_s=self._clock() - started)

    def _fetch(self, cursor: sqlite3.Cursor, columns: tuple[str, ...]) -> QueryResult:
        limits = self._limits
        rows: list[tuple[SqlValue, ...]] = []
        size = 0
        # Row by row, so that neither the row limit nor the byte budget is overshot by a batch.
        for row in cursor:
            size += _row_bytes(row)
            if len(rows) == limits.max_rows or size > limits.max_result_bytes:
                return QueryResult(columns, tuple(rows), truncated=True)
            rows.append(tuple(row))
        return QueryResult(columns, tuple(rows), truncated=False)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._uri, uri=True, autocommit=True)

    def _read_catalog(self) -> _Catalog:
        connection = self._connect()
        try:
            objects: list[tuple[str, str, str | None]] = connection.execute(
                "SELECT type, name, sql FROM sqlite_master"
            ).fetchall()
            modules = _module_names(connection)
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
        tables = frozenset(
            name.lower()
            for kind, name, _ in objects
            if kind == "table" and not name.lower().startswith("sqlite_")
        )
        return _Catalog(tables=tables, modules=modules)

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


def cap_sqlite_heap(max_bytes: int) -> None:
    """Cap the heap of every SQLite connection in this process; call once, at scoring start.

    The cap is process-wide and can only be lowered (ADR 0026), so a different second value, or
    a SQLite build that does not enforce it, raises SandboxError.
    """
    connection = sqlite3.connect(":memory:")
    try:
        (current,) = connection.execute("PRAGMA hard_heap_limit").fetchone()
        if current not in (0, max_bytes):
            raise SandboxError(f"the SQLite heap is already capped at {current} bytes")
        connection.execute(f"PRAGMA hard_heap_limit = {int(max_bytes)}").fetchone()
        # SQLite ignores the cap when memory accounting is compiled out; prove it is enforced.
        try:
            connection.execute("SELECT length(randomblob(?))", (max_bytes + 1,)).fetchone()
        except MemoryError:
            return
        raise SandboxError("this SQLite build does not enforce a heap limit")
    finally:
        connection.close()


def _module_names(connection: sqlite3.Connection) -> frozenset[str]:
    try:
        rows: list[tuple[str]] = connection.execute("PRAGMA module_list").fetchall()
    except sqlite3.DatabaseError:
        # Builds without introspection pragmas: the validator still refuses these functions.
        return frozenset()
    return frozenset(name.lower() for (name,) in rows)


def _is_utf8(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _row_bytes(row: tuple[SqlValue, ...]) -> int:
    return sum(_value_bytes(value) for value in row)


def _value_bytes(value: SqlValue) -> int:
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    if isinstance(value, bytes):
        return len(value)
    return _SCALAR_BYTES


def _is_virtual(sql: str | None) -> bool:
    return sql is not None and sql.lstrip().upper().startswith("CREATE VIRTUAL")


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of a file, read in blocks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
