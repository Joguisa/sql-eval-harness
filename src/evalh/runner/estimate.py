"""Cost estimate of a plan before any call is made (ADR 0018)."""

import json
import math
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from evalh.models import ModelSpec, Request, Usage
from evalh.runner.plan import PlannedTrial

type CostFunction = Callable[[ModelSpec, Usage], float]

# The documented margin of the expected cost against the real one, when input tokens are counted
# by the provider and the mean output length is near `expected_output_tokens` (ADR 0018).
EXPECTED_COST_MARGIN = 0.25


class TokenCounter(Protocol):
    """Counts the input tokens of a request for one model."""

    async def count_input_tokens(self, request: Request, spec: ModelSpec) -> int:
        """Return the number of input tokens the request would use."""
        ...


class ApproximateTokenCounter:
    """An offline count meant to overestimate: no key, no network, documented margin.

    Claude's current tokenizer averages about 3 to 4 characters per token on English text and
    fewer on code; counting 2.5 characters per token, plus a fixed overhead per message, errs on
    the side of more tokens (ADR 0018).
    """

    CHARS_PER_TOKEN = 2.5
    TOKENS_PER_MESSAGE = 8
    TOKENS_PER_REQUEST = 16

    def count(self, request: Request) -> int:
        """Return the approximate input tokens of request."""
        characters = len(request.system) + sum(len(m.content) for m in request.messages)
        if request.schema_for_structured_output is not None:
            characters += len(json.dumps(request.schema_for_structured_output))
        overhead = self.TOKENS_PER_REQUEST + self.TOKENS_PER_MESSAGE * len(request.messages)
        return math.ceil(characters / self.CHARS_PER_TOKEN) + overhead

    async def count_input_tokens(self, request: Request, spec: ModelSpec) -> int:
        """Return the approximate input tokens of request, whatever the model."""
        return self.count(request)


class ModelEstimate(BaseModel):
    """The estimate for the trials of one model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model_key: str
    trials: int
    input_tokens: int
    expected_output_tokens: int
    expected_cost_usd: float
    upper_bound_cost_usd: float


class Estimate(BaseModel):
    """The cost a plan is expected to have, and the most it can cost."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    models: tuple[ModelEstimate, ...]
    skipped_trials: int

    @property
    def trials(self) -> int:
        """Return the number of trials that would call a provider."""
        return sum(model.trials for model in self.models)

    @property
    def expected_cost_usd(self) -> float:
        """Return the cost with the expected output length."""
        return sum(model.expected_cost_usd for model in self.models)

    @property
    def upper_bound_cost_usd(self) -> float:
        """Return the cost if every call used its full `max_tokens` of output."""
        return sum(model.upper_bound_cost_usd for model in self.models)


async def estimate_plan(
    planned: Sequence[PlannedTrial],
    *,
    cost: CostFunction,
    counters: Mapping[str, TokenCounter],
    fallback_counter: TokenCounter,
    expected_output_tokens: int,
    skip: Callable[[PlannedTrial], bool] = lambda trial: False,
) -> Estimate:
    """Estimate the trials that would call a provider; `skip` excludes recorded or cached ones.

    Each distinct request is counted once per model, so repetitions cost no extra counting calls.
    """
    counted: dict[tuple[str, str], int] = {}
    totals: dict[str, list[float]] = {}
    skipped = 0
    for trial in planned:
        if skip(trial):
            skipped += 1
            continue
        identity = (trial.model_key, trial.request.model_dump_json())
        if identity not in counted:
            counter = counters.get(trial.spec.provider, fallback_counter)
            counted[identity] = await counter.count_input_tokens(trial.request, trial.spec)
        input_tokens = counted[identity]
        output = min(expected_output_tokens, trial.spec.max_tokens)
        expected = cost(trial.spec, Usage(input_tokens=input_tokens, output_tokens=output))
        upper = cost(
            trial.spec, Usage(input_tokens=input_tokens, output_tokens=trial.spec.max_tokens)
        )
        row = totals.setdefault(trial.model_key, [0, 0, 0, 0.0, 0.0])
        row[0] += 1
        row[1] += input_tokens
        row[2] += output
        row[3] += expected
        row[4] += upper
    return Estimate(
        models=tuple(
            ModelEstimate(
                model_key=key,
                trials=int(row[0]),
                input_tokens=int(row[1]),
                expected_output_tokens=int(row[2]),
                expected_cost_usd=row[3],
                upper_bound_cost_usd=row[4],
            )
            for key, row in totals.items()
        ),
        skipped_trials=skipped,
    )
