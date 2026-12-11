"""The asynchronous runner: bounded concurrency, retries, cache, and resume (ADRs 0015-0017)."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field
from tenacity import AsyncRetrying, RetryCallState, retry_if_exception_type, stop_after_attempt

from evalh.logging_setup import correlation_scope
from evalh.models import (
    Completion,
    RunManifest,
    Trial,
    TrialError,
    TrialErrorKind,
)
from evalh.providers.base import ContentRefused, ModelProvider, RateLimited, Transient
from evalh.runner.budget import RunBudget
from evalh.runner.cache import CachedOutcome, CacheMode, ResponseCache, cache_key
from evalh.runner.estimate import CostFunction
from evalh.runner.plan import PlannedTrial
from evalh.runner.store import RunStatus, StoreError

logger = logging.getLogger(__name__)

type Sleep = Callable[[float], Awaitable[None]]


class RunStore(Protocol):
    """The persistence the runner needs; `SqliteRunStore` implements it."""

    def create_run(self, run_id: str, manifest: RunManifest) -> None:
        """Register a new run."""
        ...

    def manifest(self, run_id: str) -> RunManifest:
        """Return the manifest of an existing run."""
        ...

    def set_status(self, run_id: str, status: RunStatus) -> None:
        """Record where the run stands."""
        ...

    def record_trial(self, trial: Trial) -> bool:
        """Persist a terminal trial; return False if its key was already recorded."""
        ...

    def recorded_keys(self, run_id: str) -> frozenset[str]:
        """Return the keys of every recorded trial of the run."""
        ...


class ProviderLimits(BaseModel):
    """How hard the runner may press one provider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    concurrency: int = Field(default=1, ge=1)
    requests_per_minute: float | None = Field(default=None, gt=0)


class RetryPolicy(BaseModel):
    """Exponential backoff with full jitter for retryable provider errors (ADR 0017)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_attempts: int = Field(default=5, ge=1)
    base_delay_s: float = Field(default=1.0, ge=0)
    max_delay_s: float = Field(default=60.0, ge=0)


class RunOutcome(BaseModel):
    """What one invocation of the runner did."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    status: RunStatus
    planned: int
    already_recorded: int
    recorded: int
    pending: int
    cache_hits: int
    abort_reason: str | None = None


class RunAborted(Exception):
    """A condition that makes every later trial pointless: a fatal error or a replay miss."""


def open_run(store: RunStore, run_id: str, manifest: RunManifest, *, resume: bool) -> None:
    """Create the run, or check that a resumed run has the same configuration (ADR 0015)."""
    if not resume:
        store.create_run(run_id, manifest)
        return
    recorded = store.manifest(run_id)
    if recorded.config_hash != manifest.config_hash:
        raise StoreError(
            f"run {run_id!r} was made with configuration {recorded.config_hash}, "
            f"not {manifest.config_hash}; start a new run instead of resuming"
        )
    store.set_status(run_id, RunStatus.RUNNING)


@dataclass
class _Tally:
    recorded: int = 0
    cache_hits: int = 0


class _StartSpacer:
    """Keeps the starts of successive requests at least `interval_s` apart."""

    def __init__(self, interval_s: float, monotonic: Callable[[], float], sleep: Sleep) -> None:
        self._interval_s = interval_s
        self._monotonic = monotonic
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._next_start = float("-inf")

    async def wait_turn(self) -> None:
        async with self._lock:
            now = self._monotonic()
            if now < self._next_start:
                await self._sleep(self._next_start - now)
                now = self._next_start
            self._next_start = now + self._interval_s


class Runner:
    """Runs planned trials against providers and records each terminal one at once."""

    def __init__(
        self,
        *,
        providers: Mapping[str, ModelProvider],
        store: RunStore,
        cache: ResponseCache,
        cache_mode: CacheMode,
        cost: CostFunction,
        limits: Mapping[str, ProviderLimits] | None = None,
        retry: RetryPolicy | None = None,
        budget: RunBudget | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._providers = dict(providers)
        self._store = store
        self._cache = cache
        self._cache_mode = cache_mode
        self._cost = cost
        self._limits = dict(limits or {})
        self._retry = retry or RetryPolicy()
        self._budget = budget
        self._clock = clock
        self._monotonic = monotonic
        self._sleep = sleep
        self._jitter = jitter

    async def run(self, run_id: str, planned: Sequence[PlannedTrial]) -> RunOutcome:
        """Run every planned trial the store does not hold yet; the run must already be open."""
        keys = [trial.trial_key for trial in planned]
        if len(set(keys)) != len(keys):
            raise ValueError("planned trials must have unique keys")
        already = self._store.recorded_keys(run_id)
        pending = [trial for trial in planned if trial.trial_key not in already]
        if self._cache_mode.calls:
            self._require_providers(pending)
        slots = self._slots(pending)
        tally = _Tally()
        status = RunStatus.ABORTED
        abort_reason: str | None = None
        with correlation_scope(run_id):
            try:
                try:
                    async with asyncio.TaskGroup() as group:
                        for trial in pending:
                            group.create_task(self._execute(run_id, trial, slots, tally))
                except* RunAborted as aborted:
                    abort_reason = str(aborted.exceptions[0])
                    logger.error("run aborted", extra={"reason": abort_reason})
                else:
                    status = RunStatus.INCOMPLETE
                    if not set(keys) - self._store.recorded_keys(run_id):
                        status = RunStatus.COMPLETED
                    elif self._budget is not None and self._budget.stopped:
                        status = RunStatus.ABORTED
                        abort_reason = f"spending cap of ${self._budget.cap_usd:.4f} reached"
                        logger.error("run stopped by its budget", extra={"reason": abort_reason})
            finally:
                # Also reached on cancellation (Ctrl+C), so an interrupted run is marked aborted.
                self._store.set_status(run_id, status)
        missing = set(keys) - self._store.recorded_keys(run_id)
        return RunOutcome(
            run_id=run_id,
            status=status,
            planned=len(planned),
            already_recorded=len(planned) - len(pending),
            recorded=tally.recorded,
            pending=len(missing),
            cache_hits=tally.cache_hits,
            abort_reason=abort_reason,
        )

    def _require_providers(self, pending: Sequence[PlannedTrial]) -> None:
        missing = sorted({trial.spec.provider for trial in pending} - set(self._providers))
        if missing:
            raise ValueError(f"no provider configured for: {', '.join(missing)}")

    def _slots(
        self, pending: Sequence[PlannedTrial]
    ) -> dict[str, tuple[asyncio.Semaphore, _StartSpacer | None]]:
        slots: dict[str, tuple[asyncio.Semaphore, _StartSpacer | None]] = {}
        for name in {trial.spec.provider for trial in pending}:
            limits = self._limits.get(name, ProviderLimits())
            spacer = None
            if limits.requests_per_minute is not None:
                interval = 60.0 / limits.requests_per_minute
                spacer = _StartSpacer(interval, self._monotonic, self._sleep)
            slots[name] = (asyncio.Semaphore(limits.concurrency), spacer)
        return slots

    async def _execute(
        self,
        run_id: str,
        planned: PlannedTrial,
        slots: Mapping[str, tuple[asyncio.Semaphore, _StartSpacer | None]],
        tally: _Tally,
    ) -> None:
        key = cache_key(planned.spec, planned.request, planned.repetition)
        cached = self._cache.get(key) if self._cache_mode.reads else None
        if cached is not None:
            tally.cache_hits += 1
            self._record(run_id, planned, cached, attempts=0, cache_hit=True, tally=tally)
            return
        if not self._cache_mode.calls:
            raise RunAborted(f"replay mode: no cached response for trial {planned.trial_key}")
        semaphore, spacer = slots[planned.spec.provider]
        async with semaphore:
            # Reserved inside the slot, so trials waiting for one hold no part of the budget.
            reserved = self._reserve(planned)
            if reserved is None:
                return
            try:
                result = await self._call(planned, spacer)
            except BaseException:
                # Cancelled or aborted in flight: the provider may still bill the call.
                self._settle(reserved, reserved)
                raise
        if result is None:
            # Failed attempts of retryable errors are not billed.
            self._settle(reserved, 0.0)
            return
        outcome, attempts = result
        trial_cost = self._outcome_cost(planned, outcome)
        # A refusal carries no usage; its reservation stays spent so that the cap still holds.
        self._settle(reserved, reserved if outcome.completion is None else trial_cost)
        # The cache is written before the store, so a crash between the two makes the retry free.
        if self._cache_mode.writes:
            self._cache.put(key, outcome)
        self._record(run_id, planned, outcome, attempts=attempts, cache_hit=False, tally=tally)

    def _reserve(self, planned: PlannedTrial) -> float | None:
        if self._budget is None:
            return 0.0
        return self._budget.reserve(planned)

    def _settle(self, reserved: float, actual: float) -> None:
        if self._budget is not None:
            self._budget.settle(reserved, actual)

    def _outcome_cost(self, planned: PlannedTrial, outcome: CachedOutcome) -> float:
        if outcome.completion is None:
            return 0.0
        return self._cost(planned.spec, outcome.completion.usage)

    async def _call(
        self, planned: PlannedTrial, spacer: _StartSpacer | None
    ) -> tuple[CachedOutcome, int] | None:
        provider = self._providers[planned.spec.provider]
        retrying = AsyncRetrying(
            stop=stop_after_attempt(self._retry.max_attempts),
            wait=self._wait,
            retry=retry_if_exception_type((RateLimited, Transient)),
            sleep=self._sleep,
            reraise=True,
        )
        attempts = 0
        try:
            async for attempt in retrying:
                with attempt:
                    attempts = attempt.retry_state.attempt_number
                    if spacer is not None:
                        await spacer.wait_turn()
                    completion: Completion = await provider.complete(planned.request, planned.spec)
        except ContentRefused as refused:
            return CachedOutcome(refusal=str(refused)), attempts
        except (RateLimited, Transient) as error:
            logger.warning(
                "trial left pending after retries",
                extra={"trial_key": planned.trial_key, "attempts": attempts, "error": str(error)},
            )
            return None
        except Exception as error:
            # Fatal and any unclassified provider failure: the run is misconfigured (ADR 0015).
            message = f"trial {planned.trial_key} failed permanently: {error}"
            raise RunAborted(message) from error
        return CachedOutcome(completion=completion), attempts

    def _wait(self, state: RetryCallState) -> float:
        exponential = self._retry.base_delay_s * 2.0 ** (state.attempt_number - 1)
        delay = min(self._retry.max_delay_s, exponential) * self._jitter()
        error = state.outcome.exception() if state.outcome is not None else None
        if isinstance(error, RateLimited) and error.retry_after_s is not None:
            delay = max(delay, error.retry_after_s)
        return delay

    def _record(
        self,
        run_id: str,
        planned: PlannedTrial,
        outcome: CachedOutcome,
        *,
        attempts: int,
        cache_hit: bool,
        tally: _Tally,
    ) -> None:
        completion = outcome.completion
        error = None
        if outcome.refusal is not None:
            error = TrialError(kind=TrialErrorKind.CONTENT_REFUSED, message=outcome.refusal)
        trial = Trial(
            run_id=run_id,
            trial_key=planned.trial_key,
            case_id=planned.case_id,
            model_key=planned.model_key,
            variant=planned.variant,
            repetition=planned.repetition,
            completion=completion,
            error=error,
            cost_usd=self._outcome_cost(planned, outcome),
            cache_hit=cache_hit,
            attempts=attempts,
            completed_at=self._clock(),
        )
        if self._store.record_trial(trial):
            tally.recorded += 1
        logger.info(
            "trial recorded",
            extra={
                "trial_key": planned.trial_key,
                "case_id": planned.case_id,
                "model_key": planned.model_key,
                "attempts": attempts,
                "cache_hit": cache_hit,
                "cost_usd": trial.cost_usd,
            },
        )
