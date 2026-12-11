"""The SQLite run store: one row per terminal trial, written as soon as it ends (ADR 0015)."""

import sqlite3
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Self

from evalh.models import RunManifest, Trial

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    config_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    manifest_json TEXT NOT NULL
);
CREATE TABLE trials (
    run_id TEXT NOT NULL REFERENCES runs (run_id),
    trial_key TEXT NOT NULL,
    case_id TEXT NOT NULL,
    model_key TEXT NOT NULL,
    repetition INTEGER NOT NULL,
    error_kind TEXT,
    cost_usd REAL NOT NULL,
    cache_hit INTEGER NOT NULL,
    completed_at TEXT NOT NULL,
    trial_zlib BLOB NOT NULL,
    PRIMARY KEY (run_id, trial_key)
);
CREATE INDEX trials_by_completion ON trials (completed_at);
"""


class RunStatus(StrEnum):
    """Where a run stands; only `completed` means every planned trial has a row."""

    RUNNING = "running"
    COMPLETED = "completed"
    INCOMPLETE = "incomplete"
    ABORTED = "aborted"


class StoreError(Exception):
    """The store cannot be used as asked, such as an unknown run or an unsupported schema."""


class SqliteRunStore:
    """Runs and their trials in one SQLite file; use as a context manager."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._connection: sqlite3.Connection | None = None

    def __enter__(self) -> Self:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # Autocommit mode: every statement below is its own transaction or uses `_transaction`.
        connection = sqlite3.connect(self._path, autocommit=True)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            _migrate(connection)
        except BaseException:
            connection.close()
            raise
        self._connection = connection
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def create_run(self, run_id: str, manifest: RunManifest) -> None:
        """Register a new run; fails if the id is taken."""
        try:
            self._db.execute(
                "INSERT INTO runs (run_id, config_hash, status, created_at, manifest_json)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    run_id,
                    manifest.config_hash,
                    RunStatus.RUNNING.value,
                    manifest.created_at.isoformat(),
                    manifest.model_dump_json(),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise StoreError(f"run {run_id!r} already exists") from error

    def manifest(self, run_id: str) -> RunManifest:
        """Return the manifest recorded when the run was created."""
        row = self._db.execute(
            "SELECT manifest_json FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if row is None:
            raise StoreError(f"unknown run {run_id!r}")
        return RunManifest.model_validate_json(row[0])

    def status(self, run_id: str) -> RunStatus:
        """Return the last status set for the run."""
        row = self._db.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise StoreError(f"unknown run {run_id!r}")
        return RunStatus(row[0])

    def set_status(self, run_id: str, status: RunStatus) -> None:
        """Record where the run stands."""
        cursor = self._db.execute(
            "UPDATE runs SET status = ? WHERE run_id = ?", (status.value, run_id)
        )
        if cursor.rowcount == 0:
            raise StoreError(f"unknown run {run_id!r}")

    def record_trial(self, trial: Trial) -> bool:
        """Persist a terminal trial at once; return False if its key was already recorded."""
        payload = zlib.compress(trial.model_dump_json().encode("utf-8"))
        error_kind = trial.error.kind.value if trial.error is not None else None
        try:
            cursor = self._db.execute(
                "INSERT INTO trials (run_id, trial_key, case_id, model_key, repetition,"
                " error_kind, cost_usd, cache_hit, completed_at, trial_zlib)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (run_id, trial_key) DO NOTHING",
                (
                    trial.run_id,
                    trial.trial_key,
                    trial.case_id,
                    trial.model_key,
                    trial.repetition,
                    error_kind,
                    trial.cost_usd,
                    int(trial.cache_hit),
                    # Stored in UTC so that text comparison orders the times.
                    trial.completed_at.astimezone(UTC).isoformat(),
                    payload,
                ),
            )
        except sqlite3.IntegrityError as error:
            raise StoreError(f"unknown run {trial.run_id!r}") from error
        return cursor.rowcount == 1

    def recorded_keys(self, run_id: str) -> frozenset[str]:
        """Return the keys of every trial of the run that has a row."""
        rows = self._db.execute("SELECT trial_key FROM trials WHERE run_id = ?", (run_id,))
        return frozenset(key for (key,) in rows)

    def trials(self, run_id: str) -> list[Trial]:
        """Return every recorded trial of the run, ordered by key."""
        rows = self._db.execute(
            "SELECT trial_zlib FROM trials WHERE run_id = ? ORDER BY trial_key", (run_id,)
        )
        return [Trial.model_validate_json(zlib.decompress(blob)) for (blob,) in rows]

    def spent_usd(self, *, run_id: str | None = None, since: datetime | None = None) -> float:
        """Return the cost of calls actually made, cache hits excluded, by run or since a time."""
        query = "SELECT COALESCE(SUM(cost_usd), 0) FROM trials WHERE cache_hit = 0"
        parameters: list[str] = []
        if run_id is not None:
            query += " AND run_id = ?"
            parameters.append(run_id)
        if since is not None:
            query += " AND completed_at >= ?"
            parameters.append(since.astimezone(UTC).isoformat())
        (total,) = self._db.execute(query, parameters).fetchone()
        return float(total)

    @property
    def _db(self) -> sqlite3.Connection:
        if self._connection is None:
            raise StoreError("the store is not open; use it as a context manager")
        return self._connection


def _migrate(connection: sqlite3.Connection) -> None:
    (version,) = connection.execute("PRAGMA user_version").fetchone()
    if version == SCHEMA_VERSION:
        return
    if version != 0:
        raise StoreError(f"unsupported store schema version {version}; expected {SCHEMA_VERSION}")
    with _transaction(connection):
        # Another process may have created the schema between the check above and the lock.
        if connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
            return
        for statement in filter(str.strip, _SCHEMA.split(";")):
            connection.execute(statement)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


@contextmanager
def _transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")
