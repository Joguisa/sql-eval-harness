from pathlib import Path

from evalh.runner.cache import CacheMode
from evalh.runner.runner import Runner
from evalh.runner.store import RunStatus, SqliteRunStore
from test_runner import NOW, Harness, Numbered, cost, plan


def test_replay_needs_no_provider(tmp_path: Path) -> None:
    planned = plan(2)
    with SqliteRunStore(tmp_path / "record.sqlite") as record_store:
        recorder = Harness(tmp_path, record_store)
        recorder.run(recorder.runner(Numbered(), mode=CacheMode.RECORD), planned, resume=False)

    with SqliteRunStore(tmp_path / "replay.sqlite") as replay_store:
        replay = Harness(tmp_path, replay_store)
        runner = Runner(
            providers={},
            store=replay_store,
            cache=replay.cache,
            cache_mode=CacheMode.REPLAY,
            cost=cost,
            clock=lambda: NOW,
        )
        outcome = replay.run(runner, planned, resume=False)

    assert outcome.status is RunStatus.COMPLETED
    assert outcome.cache_hits == len(planned)
