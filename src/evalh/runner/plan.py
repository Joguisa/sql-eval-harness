"""Expansion of an experiment into planned trials with deterministic keys (ADR 0015)."""

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Sequence

from pydantic import BaseModel, ConfigDict, Field

from evalh.models import Case, ModelSpec, Request, Variant

# Part of every trial key: changing how keys are computed must change this, so that a store
# written with the old scheme is never resumed with keys that silently stopped matching.
TRIAL_KEY_SCHEME = "evalh-trial-v1"

type RequestBuilder = Callable[[Case, Variant], Request]


class PlannedTrial(BaseModel):
    """One call the runner must make, with everything that identifies it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    trial_key: str
    case_id: str
    model_key: str
    spec: ModelSpec
    variant: Variant
    repetition: int = Field(ge=0)
    request: Request


def model_key(spec: ModelSpec) -> str:
    """Return the readable identity of a model in a plan, such as `anthropic/claude-x`."""
    return f"{spec.provider}/{spec.model}"


def trial_key(
    *, case_id: str, spec: ModelSpec, variant: Variant, repetition: int, request: Request
) -> str:
    """Return the SHA-256 of the canonical JSON of everything that defines a trial."""
    payload = {
        "scheme": TRIAL_KEY_SCHEME,
        "case_id": case_id,
        "spec": spec.model_dump(mode="json"),
        "variant": variant.model_dump(mode="json"),
        "repetition": repetition,
        "request": request.model_dump(mode="json"),
    }
    return hashlib.sha256(canonical_json(payload).encode("ascii")).hexdigest()


def canonical_json(value: object) -> str:
    """Serialize value so that equal data always gives the same text, whatever the key order."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def expand_plan(
    *,
    cases: Sequence[Case],
    specs: Sequence[ModelSpec],
    variants: Sequence[Variant],
    repetitions: int,
    build_request: RequestBuilder,
) -> list[PlannedTrial]:
    """Return the product of models, variants, cases, and repetitions, in that nesting order."""
    if repetitions < 1:
        raise ValueError("repetitions must be at least 1")
    _require_unique("case id", [case.id for case in cases])
    _require_unique("model", [model_key(spec) for spec in specs])
    _require_unique("variant", [variant.model_dump_json() for variant in variants])
    planned: list[PlannedTrial] = []
    for spec in specs:
        for variant in variants:
            for case in cases:
                request = build_request(case, variant)
                planned.extend(
                    _planned(case, spec, variant, repetition, request)
                    for repetition in range(repetitions)
                )
    return planned


def _planned(
    case: Case, spec: ModelSpec, variant: Variant, repetition: int, request: Request
) -> PlannedTrial:
    key = trial_key(
        case_id=case.id, spec=spec, variant=variant, repetition=repetition, request=request
    )
    return PlannedTrial(
        trial_key=key,
        case_id=case.id,
        model_key=model_key(spec),
        spec=spec,
        variant=variant,
        repetition=repetition,
        request=request,
    )


def _require_unique(label: str, values: Sequence[str]) -> None:
    duplicates = sorted(value for value, count in Counter(values).items() if count > 1)
    if duplicates:
        raise ValueError(f"duplicate {label} in plan: {', '.join(duplicates)}")
