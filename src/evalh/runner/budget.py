"""Spending caps: a gate before the run and reservations during it (ADR 0018)."""

import math
from collections.abc import Callable

from evalh.models import Usage
from evalh.runner.estimate import ApproximateTokenCounter, CostFunction, Estimate
from evalh.runner.plan import PlannedTrial


class BudgetExceeded(Exception):
    """The estimate of a run, with its safety factor, does not fit the spending cap."""


def check_estimate(estimate: Estimate, *, cap_usd: float, safety_factor: float) -> None:
    """Refuse a run whose expected cost times the safety factor exceeds the cap."""
    guarded = estimate.expected_cost_usd * safety_factor
    if guarded > cap_usd:
        raise BudgetExceeded(
            f"expected cost ${estimate.expected_cost_usd:.4f} x safety factor {safety_factor}"
            f" = ${guarded:.4f} exceeds the spending cap of ${cap_usd:.4f}"
        )


def remaining_cap(
    *,
    max_usd_run: float,
    run_spent_usd: float,
    max_usd_day: float | None = None,
    day_spent_usd: float = 0.0,
) -> float:
    """Return what a (possibly resumed) run may still spend under its run and daily caps."""
    cap = max_usd_run - run_spent_usd
    if max_usd_day is not None:
        cap = min(cap, max_usd_day - day_spent_usd)
    return max(cap, 0.0)


def reservation_bound(
    cost: CostFunction, *, safety_factor: float, counter: ApproximateTokenCounter | None = None
) -> Callable[[PlannedTrial], float]:
    """Return the most one trial may cost: inflated approximate input and full `max_tokens`."""
    approximate = counter or ApproximateTokenCounter()

    def bound(trial: PlannedTrial) -> float:
        input_tokens = math.ceil(approximate.count(trial.request) * safety_factor)
        usage = Usage(input_tokens=input_tokens, output_tokens=trial.spec.max_tokens)
        return cost(trial.spec, usage)

    return bound


class RunBudget:
    """Holds a cap during a run: a call starts only if its upper bound still fits.

    Once a reservation is refused, every later one is refused too, so the run stops starting
    calls instead of picking the cheap ones that still fit.
    """

    def __init__(self, *, cap_usd: float, upper_bound: Callable[[PlannedTrial], float]) -> None:
        if cap_usd < 0:
            raise ValueError("the spending cap cannot be negative")
        self._cap_usd = cap_usd
        self._upper_bound = upper_bound
        self._spent_usd = 0.0
        self._reserved_usd = 0.0
        self._stopped = False

    @property
    def cap_usd(self) -> float:
        """Return the cap this budget enforces."""
        return self._cap_usd

    @property
    def spent_usd(self) -> float:
        """Return the cost settled so far."""
        return self._spent_usd

    @property
    def stopped(self) -> bool:
        """Whether a reservation was refused."""
        return self._stopped

    def reserve(self, trial: PlannedTrial) -> float | None:
        """Reserve the upper bound of trial and return it, or None when it does not fit."""
        amount = self._upper_bound(trial)
        if self._stopped or self._spent_usd + self._reserved_usd + amount > self._cap_usd:
            self._stopped = True
            return None
        self._reserved_usd += amount
        return amount

    def settle(self, reserved: float, actual: float) -> None:
        """Replace a reservation with what the call actually cost."""
        self._reserved_usd -= reserved
        self._spent_usd += actual
