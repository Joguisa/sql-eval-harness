"""A content-addressed cache of call outcomes on disk, read and written by mode (ADR 0016)."""

import hashlib
import os
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from evalh.models import Completion, ModelSpec, Request
from evalh.runner.plan import canonical_json

# Part of every cache key: a change in what the key covers must change this, so that old entries
# are never returned for requests they do not answer.
CACHE_KEY_SCHEME = "evalh-cache-v1"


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


class CacheError(Exception):
    """A cache entry cannot be read or its key is malformed."""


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


class ResponseCache:
    """Outcomes stored as one JSON file per key under a root directory."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def get(self, key: str) -> CachedOutcome | None:
        """Return the cached outcome for key, or None when there is none."""
        path = self._path(key)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            return CachedOutcome.model_validate_json(data)
        except ValidationError as error:
            raise CacheError(f"cache entry {path} is not a valid outcome") from error

    def put(self, key: str, outcome: CachedOutcome) -> None:
        """Store outcome under key, atomically replacing any earlier entry."""
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write then rename, so an interrupted write never leaves a truncated entry behind.
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(outcome.model_dump_json().encode("utf-8"))
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def _path(self, key: str) -> Path:
        if len(key) != 64 or not all(char in "0123456789abcdef" for char in key):
            raise CacheError(f"malformed cache key {key!r}")
        return self._root / key[:2] / f"{key}.json"
