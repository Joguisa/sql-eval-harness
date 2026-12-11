import asyncio
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evalh.models import (
    Case,
    Completion,
    Difficulty,
    Message,
    ModelSpec,
    Request,
    RunManifest,
    TrialErrorKind,
    Usage,
    Variant,
)
from evalh.providers.base import ContentRefused, ModelProvider
from evalh.providers.fake_provider import FakeMode, FakeProvider
from evalh.runner.cache import CachedOutcome, CacheMode, ResponseCache, cache_key
from evalh.runner.plan import PlannedTrial, expand_plan
from evalh.runner.runner import (
    ProviderLimits,
    RetryPolicy,
    Runner,
    RunOutcome,
    open_run,
)
from evalh.runner.store import RunStatus, SqliteRunStore, StoreError

SPEC = ModelSpec(provider="fake", model="fake-1")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
RUN = "run-1"


def manifest(config_hash: str = "config-a") -> RunManifest:
    return RunManifest(
        config_hash=config_hash,
        package_version="0.0.0",
        git_sha=None,
        dependency_versions={},
        created_at=NOW,
        platform="test",
        python_version="3.12",
    )


def question(index: int) -> str:
    return f"question number {index}"


def answers(count: int) -> dict[str, str]:
    return {question(index): f"SELECT {index} AS answer" for index in range(count)}


def plan(count: int, repetitions: int = 1) -> list[PlannedTrial]:
    cases = [
        Case(
            id=f"c{index}",
            db_id="synthetic",
            question=question(index),
            gold_sql=f"SELECT {index}",
            answerable=True,
            difficulty=Difficulty.EASY,
        )
        for index in range(count)
    ]

    def build(case: Case, variant: Variant) -> Request:
        return Request(system="Answer.", messages=(Message(role="user", content=case.question),))

    return expand_plan(
        cases=cases,
        specs=[SPEC],
        variants=[Variant()],
        repetitions=repetitions,
        build_request=build,
    )


def cost(spec: ModelSpec, usage: Usage) -> float:
    return usage.input_tokens * 0.001 + usage.output_tokens * 0.002


class SleepRecorder:
    def __init__(self) -> None:
        self.delays: list[float] = []
        self.now = 0.0

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        self.now += delay
        await asyncio.sleep(0)

    def monotonic(self) -> float:
        return self.now


class CallLog:
    """Wraps a provider, yields to the loop around each call, and logs every call."""

    def __init__(self, inner: ModelProvider) -> None:
        self.inner = inner
        self.calls: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.on_call: Callable[[int], None] = lambda count: None

    async def complete(self, request: Request, spec: ModelSpec) -> Completion:
        self.calls.append(request.messages[-1].content)
        self.on_call(len(self.calls))
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0)
            return await self.inner.complete(request, spec)
        finally:
            self.in_flight -= 1


class Harness:
    def __init__(self, tmp_path: Path, store: SqliteRunStore) -> None:
        self.cache = ResponseCache(tmp_path / "cache")
        self.store = store
        self.sleep = SleepRecorder()

    def runner(
        self,
        provider: ModelProvider,
        *,
        mode: CacheMode = CacheMode.LIVE,
        concurrency: int = 4,
        retry: RetryPolicy | None = None,
        requests_per_minute: float | None = None,
    ) -> Runner:
        limits: Mapping[str, ProviderLimits] = {
            "fake": ProviderLimits(concurrency=concurrency, requests_per_minute=requests_per_minute)
        }
        return Runner(
            providers={"fake": provider},
            store=self.store,
            cache=self.cache,
            cache_mode=mode,
            cost=cost,
            limits=limits,
            retry=retry or RetryPolicy(max_attempts=4),
            clock=lambda: NOW,
            monotonic=self.sleep.monotonic,
            sleep=self.sleep,
            jitter=lambda: 1.0,
        )

    def run(self, runner: Runner, planned: Sequence[PlannedTrial], *, resume: bool) -> RunOutcome:
        open_run(self.store, RUN, manifest(), resume=resume)
        return asyncio.run(runner.run(RUN, planned))


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    with SqliteRunStore(tmp_path / "runs.sqlite") as store:
        yield Harness(tmp_path, store)


def run_until_interrupted(
    harness: Harness, provider: CallLog, planned: Sequence[PlannedTrial], *, after_calls: int
) -> None:
    open_run(harness.store, RUN, manifest(), resume=False)
    runner = harness.runner(provider, concurrency=3)

    async def main() -> None:
        task = asyncio.create_task(runner.run(RUN, planned))

        def interrupt(count: int) -> None:
            # asyncio.run turns Ctrl+C into exactly this: cancelling the main task.
            if count == after_calls:
                task.cancel()

        provider.on_call = interrupt
        await task

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main())


@pytest.mark.parametrize("after_calls", [1, 4, 9])
def test_an_interrupted_run_resumes_without_duplicating_or_losing_trials(
    harness: Harness, after_calls: int
) -> None:
    planned = plan(6, repetitions=2)
    first = CallLog(FakeProvider(answers(6)))
    run_until_interrupted(harness, first, planned, after_calls=after_calls)

    recorded_before = {trial.trial_key: trial for trial in harness.store.trials(RUN)}
    assert harness.store.status(RUN) is RunStatus.ABORTED
    assert len(recorded_before) < len(planned)
    # Calls were in flight when the interrupt came, and they left no row behind.
    assert len(first.calls) > len(recorded_before)

    second = CallLog(FakeProvider(answers(6)))
    outcome = harness.run(harness.runner(second), planned, resume=True)

    trials = harness.store.trials(RUN)
    assert outcome.status is RunStatus.COMPLETED
    assert outcome.already_recorded == len(recorded_before)
    assert outcome.recorded == len(planned) - len(recorded_before)
    assert outcome.pending == 0
    assert sorted(trial.trial_key for trial in trials) == sorted(t.trial_key for t in planned)
    # Nothing recorded before the interruption was called again or overwritten.
    assert len(second.calls) == len(planned) - len(recorded_before)
    assert all(recorded_before[t.trial_key] == t for t in trials if t.trial_key in recorded_before)


def test_a_run_with_transient_failures_completes(harness: Harness) -> None:
    schedules = {
        question(0): [FakeMode.TRANSIENT_ERROR, FakeMode.RATE_LIMIT, FakeMode.CORRECT],
        question(1): [FakeMode.TIMEOUT, FakeMode.CORRECT],
        question(2): [FakeMode.RATE_LIMIT, FakeMode.RATE_LIMIT, FakeMode.CORRECT],
    }
    provider = FakeProvider(answers(5), schedules=schedules, retry_after_s=7.5)

    outcome = harness.run(harness.runner(provider), plan(5), resume=False)

    assert outcome.status is RunStatus.COMPLETED
    assert outcome.recorded == 5
    attempts = {trial.case_id: trial.attempts for trial in harness.store.trials(RUN)}
    assert attempts == {"c0": 3, "c1": 2, "c2": 3, "c3": 1, "c4": 1}
    # Backoff is 1, 2, ... seconds; a rate limit waits at least its retry-after.
    assert sorted(harness.sleep.delays) == [1.0, 1.0, 7.5, 7.5, 7.5]


def test_exhausted_retries_leave_the_trial_pending_until_resume(harness: Harness) -> None:
    always_failing = {question(1): [FakeMode.TRANSIENT_ERROR]}
    flaky = FakeProvider(answers(3), schedules=always_failing)
    retry = RetryPolicy(max_attempts=4, base_delay_s=1.0, max_delay_s=3.0)

    first = harness.run(harness.runner(flaky, retry=retry), plan(3), resume=False)

    assert first.status is RunStatus.INCOMPLETE
    assert first.pending == 1
    assert {trial.case_id for trial in harness.store.trials(RUN)} == {"c0", "c2"}
    assert harness.sleep.delays == [1.0, 2.0, 3.0]

    second = harness.run(harness.runner(FakeProvider(answers(3))), plan(3), resume=True)

    assert second.status is RunStatus.COMPLETED
    assert (second.already_recorded, second.recorded, second.pending) == (2, 1, 0)


def test_a_fatal_error_aborts_the_run_and_resume_finishes_it(harness: Harness) -> None:
    incomplete_script = answers(4)
    del incomplete_script[question(2)]
    provider = CallLog(FakeProvider(incomplete_script))

    first = harness.run(harness.runner(provider, concurrency=1), plan(4), resume=False)

    assert first.status is RunStatus.ABORTED
    assert first.abort_reason is not None
    assert "no scripted answer" in first.abort_reason
    assert "c2" not in {trial.case_id for trial in harness.store.trials(RUN)}
    assert harness.store.status(RUN) is RunStatus.ABORTED

    second = harness.run(harness.runner(FakeProvider(answers(4))), plan(4), resume=True)

    assert second.status is RunStatus.COMPLETED
    assert len(harness.store.trials(RUN)) == 4


class Refusing:
    def __init__(self, inner: ModelProvider, refused_question: str) -> None:
        self.inner = inner
        self.refused_question = refused_question
        self.calls = 0

    async def complete(self, request: Request, spec: ModelSpec) -> Completion:
        self.calls += 1
        if request.messages[-1].content == self.refused_question:
            raise ContentRefused("the model declined")
        return await self.inner.complete(request, spec)


def test_a_refusal_is_a_terminal_trial_that_replay_reproduces(
    harness: Harness, tmp_path: Path
) -> None:
    provider = Refusing(FakeProvider(answers(2)), question(1))
    outcome = harness.run(harness.runner(provider, mode=CacheMode.RECORD), plan(2), resume=False)

    assert outcome.status is RunStatus.COMPLETED
    refused = next(trial for trial in harness.store.trials(RUN) if trial.case_id == "c1")
    assert refused.error is not None
    assert refused.error.kind is TrialErrorKind.CONTENT_REFUSED
    assert refused.cost_usd == 0.0

    with SqliteRunStore(tmp_path / "replay.sqlite") as replay_store:
        replay = Harness(tmp_path, replay_store)
        never_called = Refusing(FakeProvider({}), "")
        replay_outcome = replay.run(
            replay.runner(never_called, mode=CacheMode.REPLAY), plan(2), resume=False
        )
        assert replay_outcome.cache_hits == 2
        assert never_called.calls == 0
        replayed = {trial.case_id: trial.error for trial in replay_store.trials(RUN)}
    assert replayed["c1"] == refused.error


class Numbered:
    """Answers each call with a different text, like a model sampled at temperature above 0."""

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: Request, spec: ModelSpec) -> Completion:
        self.calls += 1
        return Completion(
            text=f"answer {self.calls}",
            usage=Usage(input_tokens=10, output_tokens=2),
            latency_s=0.0,
            stop_reason="end_turn",
        )


def test_replay_returns_each_repetition_its_own_answer(harness: Harness, tmp_path: Path) -> None:
    planned = plan(2, repetitions=3)
    recorded = harness.run(harness.runner(Numbered(), mode=CacheMode.RECORD), planned, resume=False)
    assert recorded.status is RunStatus.COMPLETED
    original = {t.trial_key: t.completion for t in harness.store.trials(RUN)}

    with SqliteRunStore(tmp_path / "replay.sqlite") as replay_store:
        replay = Harness(tmp_path, replay_store)
        never_called = Numbered()
        outcome = replay.run(
            replay.runner(never_called, mode=CacheMode.REPLAY), planned, resume=False
        )
        replayed = {t.trial_key: t for t in replay_store.trials(RUN)}

    assert outcome.cache_hits == len(planned)
    assert never_called.calls == 0
    assert {key: trial.completion for key, trial in replayed.items()} == original
    assert len({trial.completion.text for trial in replayed.values() if trial.completion}) == 6
    assert all(trial.cache_hit and trial.attempts == 0 for trial in replayed.values())
    # A cache hit still carries what the call cost, for cost-per-answer reporting.
    assert all(trial.cost_usd == pytest.approx(0.014) for trial in replayed.values())


def test_replay_without_an_entry_aborts_before_any_call(harness: Harness) -> None:
    provider = Numbered()
    outcome = harness.run(harness.runner(provider, mode=CacheMode.REPLAY), plan(2), resume=False)

    assert outcome.status is RunStatus.ABORTED
    assert outcome.abort_reason is not None
    assert "replay mode" in outcome.abort_reason
    assert provider.calls == 0


def test_auto_mode_calls_only_for_missing_entries(harness: Harness) -> None:
    planned = plan(3)
    first = planned[0]
    harness.cache.put(
        cache_key(first.spec, first.request, first.repetition),
        CachedOutcome(refusal="from an earlier run"),
    )
    provider = Numbered()

    outcome = harness.run(harness.runner(provider, mode=CacheMode.AUTO), planned, resume=False)

    assert (outcome.cache_hits, provider.calls) == (1, 2)
    for trial in planned:
        assert harness.cache.get(cache_key(trial.spec, trial.request, trial.repetition))


def test_live_mode_neither_reads_nor_writes_the_cache(harness: Harness) -> None:
    planned = plan(2)
    first = planned[0]
    key = cache_key(first.spec, first.request, first.repetition)
    harness.cache.put(key, CachedOutcome(refusal="stale"))
    provider = Numbered()

    outcome = harness.run(harness.runner(provider, mode=CacheMode.LIVE), planned, resume=False)

    assert (outcome.cache_hits, provider.calls) == (0, 2)
    assert harness.cache.get(key) == CachedOutcome(refusal="stale")
    second = planned[1]
    assert harness.cache.get(cache_key(second.spec, second.request, second.repetition)) is None


def test_concurrency_never_exceeds_the_provider_limit(harness: Harness) -> None:
    provider = CallLog(FakeProvider(answers(8)))
    outcome = harness.run(harness.runner(provider, concurrency=2), plan(8), resume=False)

    assert outcome.status is RunStatus.COMPLETED
    assert provider.max_in_flight == 2


def test_requests_per_minute_spaces_the_starts(harness: Harness) -> None:
    provider = FakeProvider(answers(3))
    runner = harness.runner(provider, concurrency=3, requests_per_minute=60)

    outcome = harness.run(runner, plan(3), resume=False)

    assert outcome.status is RunStatus.COMPLETED
    assert harness.sleep.delays == [1.0, 1.0]


def test_resuming_with_another_configuration_is_refused(harness: Harness) -> None:
    open_run(harness.store, RUN, manifest("config-a"), resume=False)
    with pytest.raises(StoreError, match="start a new run"):
        open_run(harness.store, RUN, manifest("config-b"), resume=True)


def test_a_completed_run_resumed_calls_nothing(harness: Harness) -> None:
    harness.run(harness.runner(FakeProvider(answers(3))), plan(3), resume=False)
    provider = CallLog(FakeProvider(answers(3)))

    outcome = harness.run(harness.runner(provider), plan(3), resume=True)

    assert outcome.status is RunStatus.COMPLETED
    assert (outcome.already_recorded, outcome.recorded, provider.calls) == (3, 0, [])


def test_duplicate_keys_and_missing_providers_are_rejected(harness: Harness) -> None:
    open_run(harness.store, RUN, manifest(), resume=False)
    runner = harness.runner(FakeProvider(answers(1)))
    planned = plan(1)
    with pytest.raises(ValueError, match="unique keys"):
        asyncio.run(runner.run(RUN, [*planned, *planned]))

    other = planned[0].model_copy(update={"spec": ModelSpec(provider="other", model="m")})
    with pytest.raises(ValueError, match="no provider configured for: other"):
        asyncio.run(runner.run(RUN, [other]))


def test_trials_carry_cost_and_attempts(harness: Harness) -> None:
    harness.run(harness.runner(FakeProvider(answers(1))), plan(1), resume=False)
    (trial,) = harness.store.trials(RUN)
    assert trial.completion is not None
    usage = trial.completion.usage
    assert trial.cost_usd == pytest.approx(cost(SPEC, usage))
    assert (trial.attempts, trial.cache_hit, trial.completed_at) == (1, False, NOW)
    assert Counter(t.case_id for t in harness.store.trials(RUN)) == {"c0": 1}
