from pathlib import Path

import pytest
from pydantic import ValidationError

from evalh.models import Completion, Message, ModelSpec, Request, Usage
from evalh.runner.cache import CachedOutcome, CacheError, CacheMode, ResponseCache, cache_key

SPEC = ModelSpec(provider="fake", model="fake-1")
REQUEST = Request(system="Answer.", messages=(Message(role="user", content="q"),))
COMPLETION = Completion(
    text="SELECT 1", usage=Usage(input_tokens=2, output_tokens=2), latency_s=0.0, stop_reason="x"
)


def test_modes_read_write_and_call_as_documented() -> None:
    table = {mode: (mode.reads, mode.writes, mode.calls) for mode in CacheMode}
    assert table == {
        CacheMode.LIVE: (False, False, True),
        CacheMode.RECORD: (False, True, True),
        CacheMode.REPLAY: (True, False, False),
        CacheMode.AUTO: (True, True, True),
    }


def test_key_covers_spec_request_and_repetition() -> None:
    other_spec = ModelSpec(provider="fake", model="fake-1", max_tokens=10)
    other_request = Request(system="Other.", messages=REQUEST.messages)
    keys = {
        cache_key(SPEC, REQUEST, 0),
        cache_key(SPEC, REQUEST, 1),
        cache_key(other_spec, REQUEST, 0),
        cache_key(SPEC, other_request, 0),
    }
    assert len(keys) == 4
    assert cache_key(SPEC, REQUEST, 0) == cache_key(SPEC, REQUEST, 0)


def test_round_trip_of_completions_and_refusals(tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path)
    completion_key = cache_key(SPEC, REQUEST, 0)
    refusal_key = cache_key(SPEC, REQUEST, 1)

    assert cache.get(completion_key) is None
    cache.put(completion_key, CachedOutcome(completion=COMPLETION))
    cache.put(refusal_key, CachedOutcome(refusal="declined"))

    assert cache.get(completion_key) == CachedOutcome(completion=COMPLETION)
    assert cache.get(refusal_key) == CachedOutcome(refusal="declined")
    assert not list(tmp_path.rglob(".tmp-*"))


def test_put_replaces_an_entry(tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path)
    key = cache_key(SPEC, REQUEST, 0)
    cache.put(key, CachedOutcome(refusal="first"))
    cache.put(key, CachedOutcome(refusal="second"))
    assert cache.get(key) == CachedOutcome(refusal="second")


def test_a_corrupt_entry_is_reported(tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path)
    key = cache_key(SPEC, REQUEST, 0)
    cache.put(key, CachedOutcome(refusal="x"))
    next(tmp_path.rglob("*.json")).write_text("{not json", encoding="utf-8")

    with pytest.raises(CacheError, match="not a valid outcome"):
        cache.get(key)


@pytest.mark.parametrize("key", ["../../etc/passwd", "ABC", "g" * 64])
def test_malformed_keys_never_reach_the_file_system(tmp_path: Path, key: str) -> None:
    with pytest.raises(CacheError, match="malformed cache key"):
        ResponseCache(tmp_path).get(key)


def test_an_outcome_is_a_completion_or_a_refusal() -> None:
    with pytest.raises(ValidationError):
        CachedOutcome()
    with pytest.raises(ValidationError):
        CachedOutcome(completion=COMPLETION, refusal="x")
