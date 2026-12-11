import asyncio
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from evalh.models import Case, Difficulty, Message, ModelSpec, Request, RunManifest, Variant
from evalh.pricing import ModelPrice, Multipliers, PricingTable
from evalh.providers.fake_provider import FakeMode, FakeProvider, FakeTokenCounter
from evalh.runner.budget import (
    BudgetExceeded,
    RunBudget,
    check_estimate,
    remaining_cap,
    reservation_bound,
)
from evalh.runner.cache import CacheMode, ResponseCache
from evalh.runner.estimate import (
    EXPECTED_COST_MARGIN,
    ApproximateTokenCounter,
    Estimate,
    estimate_plan,
)
from evalh.runner.plan import PlannedTrial, expand_plan
from evalh.runner.runner import RetryPolicy, Runner, RunOutcome, open_run
from evalh.runner.store import RunStatus, SqliteRunStore

SPEC = ModelSpec(provider="fake", model="fake-priced", max_tokens=64)
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
SYSTEM = "Answer with one SQLite query."
# Stated assumption of the estimate in these tests; the answers below average about 8 words.
EXPECTED_OUTPUT_TOKENS = 7
PRICING = PricingTable(
    currency="USD",
    max_age_days=60,
    multipliers=Multipliers(
        cache_write_5m=1.25, cache_write_1h=2.0, batch=0.5, as_of=date(2026, 12, 10), source="t"
    ),
    models={
        "fake/fake-priced": ModelPrice(
            input_per_mtok=3.0,
            output_per_mtok=15.0,
            cache_read_multiplier=0.1,
            as_of=date(2026, 12, 10),
            source="test",
        )
    },
)


def question(index: int) -> str:
    return f"question number {index} about the albums of one artist"


def answer(index: int) -> str:
    # Deterministic lengths from 1 to 15 words, unevenly spread, like real answers.
    length = (index * 7) % 15 + 1
    return " ".join(["SELECT"] + ["x"] * (length - 1))


def plan(count: int, repetitions: int = 2) -> list[PlannedTrial]:
    cases = [
        Case(
            id=f"c{index}",
            db_id="synthetic",
            question=question(index),
            gold_sql="SELECT 1",
            answerable=True,
            difficulty=Difficulty.MEDIUM,
        )
        for index in range(count)
    ]

    def build(case: Case, variant: Variant) -> Request:
        return Request(system=SYSTEM, messages=(Message(role="user", content=case.question),))

    return expand_plan(
        cases=cases,
        specs=[SPEC],
        variants=[Variant()],
        repetitions=repetitions,
        build_request=build,
    )


def provider(count: int) -> FakeProvider:
    return FakeProvider({question(index): answer(index) for index in range(count)})


def estimate(planned: list[PlannedTrial], *, offline: bool = False) -> Estimate:
    counters = {} if offline else {"fake": FakeTokenCounter()}
    return asyncio.run(
        estimate_plan(
            planned,
            cost=PRICING.cost,
            counters=counters,
            fallback_counter=ApproximateTokenCounter(),
            expected_output_tokens=EXPECTED_OUTPUT_TOKENS,
        )
    )


def manifest() -> RunManifest:
    return RunManifest(
        config_hash="h",
        package_version="0",
        git_sha=None,
        dependency_versions={},
        created_at=NOW,
        platform="t",
        python_version="3.12",
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteRunStore]:
    with SqliteRunStore(tmp_path / "runs.sqlite") as opened:
        yield opened


def run(
    store: SqliteRunStore,
    tmp_path: Path,
    planned: list[PlannedTrial],
    fake: FakeProvider,
    *,
    budget: RunBudget | None = None,
    resume: bool = False,
) -> RunOutcome:
    open_run(store, "run-1", manifest(), resume=resume)

    async def no_wait(delay: float) -> None:
        await asyncio.sleep(0)

    runner = Runner(
        providers={"fake": fake},
        store=store,
        cache=ResponseCache(tmp_path / "cache"),
        cache_mode=CacheMode.LIVE,
        cost=PRICING.cost,
        retry=RetryPolicy(max_attempts=2),
        budget=budget,
        clock=lambda: NOW,
        sleep=no_wait,
    )
    return asyncio.run(runner.run("run-1", planned))


def test_the_estimate_matches_the_cost_of_a_fake_run_within_the_documented_margin(
    store: SqliteRunStore, tmp_path: Path
) -> None:
    planned = plan(30)
    predicted = estimate(planned)

    outcome = run(store, tmp_path, planned, provider(30))
    actual = store.spent_usd(run_id="run-1")

    assert outcome.status is RunStatus.COMPLETED
    assert actual == pytest.approx(sum(t.cost_usd for t in store.trials("run-1")))
    assert actual > 0
    assert abs(predicted.expected_cost_usd - actual) / actual <= EXPECTED_COST_MARGIN
    assert actual <= predicted.upper_bound_cost_usd
    # Offline, without the provider's own counter, the bound still holds.
    assert actual <= estimate(planned, offline=True).upper_bound_cost_usd


def test_each_distinct_request_is_counted_once() -> None:
    class Counting:
        def __init__(self) -> None:
            self.calls = 0

        async def count_input_tokens(self, request: Request, spec: ModelSpec) -> int:
            self.calls += 1
            return 10

    counter = Counting()
    result = asyncio.run(
        estimate_plan(
            plan(4, repetitions=3),
            cost=PRICING.cost,
            counters={"fake": counter},
            fallback_counter=ApproximateTokenCounter(),
            expected_output_tokens=5,
        )
    )
    assert counter.calls == 4
    assert result.trials == 12
    assert result.models[0].input_tokens == 120
    assert result.models[0].expected_output_tokens == 60


def test_skipped_trials_are_excluded_and_output_is_capped_by_max_tokens() -> None:
    planned = plan(3, repetitions=1)
    result = asyncio.run(
        estimate_plan(
            planned,
            cost=PRICING.cost,
            counters={},
            fallback_counter=ApproximateTokenCounter(),
            expected_output_tokens=10_000,
            skip=lambda trial: trial.case_id == "c0",
        )
    )
    assert (result.trials, result.skipped_trials) == (2, 1)
    assert result.models[0].expected_output_tokens == 2 * SPEC.max_tokens
    assert result.expected_cost_usd == pytest.approx(result.upper_bound_cost_usd)


def test_the_approximate_counter_overestimates_plain_text() -> None:
    request = Request(
        system="You translate questions into SQLite queries for the Chinook database.",
        messages=(Message(role="user", content="How many tracks are longer than five minutes?"),),
    )
    words = len(request.system.split()) + len(request.messages[0].content.split())
    assert ApproximateTokenCounter().count(request) > 2 * words


def test_the_gate_refuses_an_estimate_over_the_cap() -> None:
    predicted = estimate(plan(30))
    cap = predicted.expected_cost_usd * 1.4
    check_estimate(predicted, cap_usd=cap, safety_factor=1.2)
    with pytest.raises(BudgetExceeded, match="exceeds the spending cap"):
        check_estimate(predicted, cap_usd=cap, safety_factor=1.5)


def test_a_run_stops_at_its_cap_and_resumes_under_a_larger_one(
    store: SqliteRunStore, tmp_path: Path
) -> None:
    planned = plan(10, repetitions=1)
    bound = reservation_bound(PRICING.cost, safety_factor=1.5)
    # Room for one full upper bound plus a little: the cap stops the run after a few trials.
    cap = bound(planned[0]) * 1.2
    budget = RunBudget(cap_usd=cap, upper_bound=bound)

    first = run(store, tmp_path, planned, provider(10), budget=budget)

    assert first.status is RunStatus.ABORTED
    assert first.abort_reason is not None
    assert "spending cap" in first.abort_reason
    assert 0 < first.recorded < len(planned)
    assert budget.spent_usd <= cap
    assert store.spent_usd(run_id="run-1") == pytest.approx(budget.spent_usd)

    larger = RunBudget(cap_usd=1.0, upper_bound=bound)
    second = run(store, tmp_path, planned, provider(10), budget=larger, resume=True)

    assert second.status is RunStatus.COMPLETED
    assert second.recorded == len(planned) - first.recorded


def test_exhausted_retries_release_their_reservation(store: SqliteRunStore, tmp_path: Path) -> None:
    fake = FakeProvider(
        {question(0): answer(0)}, schedules={question(0): [FakeMode.TRANSIENT_ERROR]}
    )
    budget = RunBudget(cap_usd=1.0, upper_bound=lambda trial: 0.25)

    outcome = run(store, tmp_path, plan(1, repetitions=1), fake, budget=budget)

    assert outcome.status is RunStatus.INCOMPLETE
    assert budget.spent_usd == 0.0
    assert not budget.stopped


def test_reservations_never_exceed_the_cap() -> None:
    trial = plan(1, repetitions=1)[0]
    budget = RunBudget(cap_usd=1.0, upper_bound=lambda planned: 0.4)

    first = budget.reserve(trial)
    second = budget.reserve(trial)
    assert (first, second) == (0.4, 0.4)
    assert budget.reserve(trial) is None
    assert budget.stopped

    budget.settle(0.4, 0.1)
    budget.settle(0.4, 0.4)
    assert budget.spent_usd == pytest.approx(0.5)
    # Once stopped, a budget does not pick up cheaper calls that would still fit.
    assert budget.reserve(trial) is None


def test_a_negative_cap_is_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        RunBudget(cap_usd=-1.0, upper_bound=lambda trial: 0.0)


def test_daily_spend_counts_calls_since_a_time_across_runs(
    store: SqliteRunStore, tmp_path: Path
) -> None:
    run(store, tmp_path, plan(2, repetitions=1), provider(2))
    total = store.spent_usd()

    assert total > 0
    assert store.spent_usd(since=NOW - timedelta(hours=1)) == pytest.approx(total)
    assert store.spent_usd(since=NOW + timedelta(seconds=1)) == 0.0
    assert store.spent_usd(run_id="other") == 0.0


def test_the_remaining_cap_takes_the_tighter_of_run_and_day() -> None:
    assert remaining_cap(max_usd_run=10.0, run_spent_usd=4.0) == pytest.approx(6.0)
    assert remaining_cap(
        max_usd_run=10.0, run_spent_usd=4.0, max_usd_day=8.0, day_spent_usd=5.0
    ) == pytest.approx(3.0)
    assert remaining_cap(max_usd_run=1.0, run_spent_usd=2.0) == 0.0
