"""What the runner needs from persistence and caching, owned by the application layer (ADR 0022)."""

import hashlib
from enum import StrEnum
from typing import Protocol, Self

from pydantic import BaseModel, ConfigDict, model_validator

from evalh.models import Completion, ModelSpec, Request, RunManifest, Trial
from evalh.runner.plan import canonical_json

# Part of every cache key: a change in what the key covers must change this, so that old entries
# are never returned for requests they do not answer.
CACHE_KEY_SCHEME = "evalh-cache-v1"


class RunStatus(StrEnum):
    """Where a run stands; only `completed` means every planned trial has a row."""

    RUNNING = "running"
    COMPLETED = "completed"
    INCOMPLETE = "incomplete"
    ABORTED = "aborted"


class StoreError(Exception):
    """The store cannot be used as asked, such as an unknown run or an unsupported schema."""


class CacheMode(StrEnum):
    """How a run uses the response cache."""

    LIVE = "live"
    RECORD = "record"
    REPLAY = "replay"
    AUTO = "auto"

    @property
    def reads(self) -> bool:
        """Whether a cached outcome is used instead of a call."""
        return self in (CacheMode.REPLAY, CacheMode.AUTO)

    @property
    def writes(self) -> bool:
        """Whether the outcome of a fresh call is stored."""
        return self in (CacheMode.RECORD, CacheMode.AUTO)

    @property
    def calls(self) -> bool:
        """Whether the provider may be called at all."""
        return self is not CacheMode.REPLAY


class CachedOutcome(BaseModel):
    """What a call returned: a completion, or the message of a refusal, which replay must repeat."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    completion: Completion | None = None
    refusal: str | None = None

    @model_validator(mode="after")
    def _exactly_one_outcome(self) -> Self:
        if (self.completion is None) == (self.refusal is None):
            raise ValueError("a cached outcome is either a completion or a refusal")
        return self


def cache_key(spec: ModelSpec, request: Request, repetition: int) -> str:
    """Return the SHA-256 of what is sent to the model, plus the repetition index."""
    payload = {
        "scheme": CACHE_KEY_SCHEME,
        "spec": spec.model_dump(mode="json"),
        "request": request.model_dump(mode="json"),
        "repetition": repetition,
    }
    return hashlib.sha256(canonical_json(payload).encode("ascii")).hexdigest()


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


class ResponseStore(Protocol):
    """The response cache the runner needs; `ResponseCache` implements it."""

    def get(self, key: str) -> CachedOutcome | None:
        """Return the cached outcome for key, or None when there is none."""
        ...

    def put(self, key: str, outcome: CachedOutcome) -> None:
        """Store outcome under key, replacing any earlier entry."""
        ...
