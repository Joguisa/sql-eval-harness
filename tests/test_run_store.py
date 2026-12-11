import sqlite3
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalh.models import (
    Completion,
    RunManifest,
    Trial,
    TrialError,
    TrialErrorKind,
    Usage,
    Variant,
)
from evalh.runner.store import RunStatus, SqliteRunStore, StoreError

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
MANIFEST = RunManifest(
    config_hash="abc",
    package_version="0.0.0",
    git_sha=None,
    dependency_versions={"pydantic": "2"},
    created_at=NOW,
    platform="test",
    python_version="3.12",
)


def trial(key: str, *, run_id: str = "run-1", refused: bool = False) -> Trial:
    completion = Completion(
        text=f"SELECT '{key}'",
        usage=Usage(input_tokens=10, output_tokens=4, cache_read_tokens=2),
        latency_s=0.5,
        stop_reason="end_turn",
        raw={"nested": {"values": [1, 2, 3]}},
    )
    return Trial(
        run_id=run_id,
        trial_key=key,
        case_id="c1",
        model_key="fake/fake-1",
        variant=Variant(few_shot=3),
        repetition=0,
        completion=None if refused else completion,
        error=TrialError(kind=TrialErrorKind.CONTENT_REFUSED, message="no") if refused else None,
        cost_usd=0.25,
        cache_hit=False,
        attempts=2,
        completed_at=NOW,
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteRunStore]:
    with SqliteRunStore(tmp_path / "runs.sqlite") as opened:
        opened.create_run("run-1", MANIFEST)
        yield opened


def test_a_recorded_trial_round_trips_exactly(store: SqliteRunStore) -> None:
    recorded = [trial("a"), trial("b", refused=True)]
    for item in recorded:
        assert store.record_trial(item)

    assert store.trials("run-1") == recorded
    assert store.recorded_keys("run-1") == {"a", "b"}


def test_recording_the_same_key_twice_keeps_one_row(store: SqliteRunStore) -> None:
    assert store.record_trial(trial("a"))
    assert not store.record_trial(trial("a"))
    assert len(store.trials("run-1")) == 1


def test_the_same_key_in_another_run_is_a_different_trial(store: SqliteRunStore) -> None:
    store.create_run("run-2", MANIFEST)
    assert store.record_trial(trial("a"))
    assert store.record_trial(trial("a", run_id="run-2"))
    assert store.recorded_keys("run-2") == {"a"}


def test_a_trial_of_an_unknown_run_is_refused(store: SqliteRunStore) -> None:
    with pytest.raises(StoreError, match="unknown run 'nope'"):
        store.record_trial(trial("a", run_id="nope"))


def test_run_ids_are_unique(store: SqliteRunStore) -> None:
    with pytest.raises(StoreError, match="already exists"):
        store.create_run("run-1", MANIFEST)


def test_manifest_and_status_are_kept(store: SqliteRunStore) -> None:
    assert store.manifest("run-1") == MANIFEST
    assert store.status("run-1") is RunStatus.RUNNING

    store.set_status("run-1", RunStatus.INCOMPLETE)

    assert store.status("run-1") is RunStatus.INCOMPLETE


@pytest.mark.parametrize(
    "operation",
    [
        lambda store: store.manifest("nope"),
        lambda store: store.status("nope"),
        lambda store: store.set_status("nope", RunStatus.ABORTED),
    ],
    ids=["manifest", "status", "set_status"],
)
def test_unknown_runs_are_reported(
    store: SqliteRunStore, operation: Callable[[SqliteRunStore], object]
) -> None:
    with pytest.raises(StoreError, match="unknown run 'nope'"):
        operation(store)


def test_rows_survive_reopening(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "runs.sqlite"
    with SqliteRunStore(path) as first:
        first.create_run("run-1", MANIFEST)
        first.record_trial(trial("a"))

    with SqliteRunStore(path) as second:
        assert second.recorded_keys("run-1") == {"a"}
        assert not second.record_trial(trial("a"))


def test_an_unknown_schema_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "runs.sqlite"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version = 99")
    connection.close()

    with (
        pytest.raises(StoreError, match="unsupported store schema version 99"),
        SqliteRunStore(path),
    ):
        pass


def test_a_closed_store_cannot_be_used(tmp_path: Path) -> None:
    store = SqliteRunStore(tmp_path / "runs.sqlite")
    with pytest.raises(StoreError, match="not open"):
        store.recorded_keys("run-1")
