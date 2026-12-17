"""A content-addressed cache of call outcomes on disk, read and written by mode (ADR 0016)."""

import os
import tempfile
from pathlib import Path

from pydantic import ValidationError

from evalh.runner.ports import CACHE_KEY_SCHEME, CachedOutcome, CacheMode, cache_key

# Re-exported only so that the protected tests keep importing these names from here (ADR 0022).
__all__ = [
    "CACHE_KEY_SCHEME",
    "CacheError",
    "CacheMode",
    "CachedOutcome",
    "ResponseCache",
    "cache_key",
]


class CacheError(Exception):
    """A cache entry cannot be read or its key is malformed."""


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
