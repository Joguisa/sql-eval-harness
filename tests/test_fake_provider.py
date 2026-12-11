import asyncio

import pytest

from evalh.models import Completion, Message, ModelSpec, Request
from evalh.providers.base import (
    Fatal,
    ModelProvider,
    ProviderError,
    ProviderTimeout,
    RateLimited,
    Transient,
)
from evalh.providers.fake_provider import (
    INVALID_SQL,
    INVENTED_IDENTIFIERS_SQL,
    FakeMode,
    FakeProvider,
)

QUESTION = "How many artists are there?"
ANSWER = "SELECT COUNT(*) FROM Artist"
SPEC = ModelSpec(provider="fake", model="fake-1")


def request_for(question: str = QUESTION) -> Request:
    return Request(
        system="Answer with one SQLite query.", messages=(Message(role="user", content=question),)
    )


def complete(provider: ModelProvider, request: Request | None = None) -> Completion:
    return asyncio.run(provider.complete(request or request_for(), SPEC))


def test_correct_mode_returns_the_scripted_answer_with_usage() -> None:
    completion = complete(FakeProvider({QUESTION: ANSWER}))

    assert completion.text == ANSWER
    assert completion.usage.input_tokens == 10
    assert completion.usage.output_tokens == 4
    assert completion.stop_reason == "end_turn"
    assert completion.raw == {"mode": "correct"}


@pytest.mark.parametrize(
    ("mode", "text"),
    [
        (FakeMode.INVALID_SQL, INVALID_SQL),
        (FakeMode.INVENTED_IDENTIFIERS, INVENTED_IDENTIFIERS_SQL),
    ],
)
def test_wrong_answer_modes(mode: FakeMode, text: str) -> None:
    assert complete(FakeProvider({QUESTION: ANSWER}, mode=mode)).text == text


@pytest.mark.parametrize(
    ("mode", "error"),
    [
        (FakeMode.TIMEOUT, ProviderTimeout),
        (FakeMode.TRANSIENT_ERROR, Transient),
        (FakeMode.RATE_LIMIT, RateLimited),
    ],
)
def test_failure_modes_raise_the_provider_errors(
    mode: FakeMode, error: type[ProviderError]
) -> None:
    with pytest.raises(error):
        complete(FakeProvider({QUESTION: ANSWER}, mode=mode))


def test_timeout_is_retryable_and_rate_limit_carries_the_delay() -> None:
    assert issubclass(ProviderTimeout, Transient)
    with pytest.raises(RateLimited) as caught:
        complete(FakeProvider({QUESTION: ANSWER}, mode=FakeMode.RATE_LIMIT, retry_after_s=2.5))
    assert caught.value.retry_after_s == 2.5


def test_schedule_fails_then_succeeds_and_repeats_the_last_mode() -> None:
    provider = FakeProvider(
        {QUESTION: ANSWER},
        schedules={QUESTION: [FakeMode.TRANSIENT_ERROR, FakeMode.RATE_LIMIT, FakeMode.CORRECT]},
    )

    with pytest.raises(Transient):
        complete(provider)
    with pytest.raises(RateLimited):
        complete(provider)
    third = complete(provider)
    fourth = complete(provider)

    assert third.text == fourth.text == ANSWER
    assert third.provider_meta == {"attempt": 3}
    assert fourth.provider_meta == {"attempt": 4}


def test_attempts_are_counted_per_call_not_globally() -> None:
    other = "List all genres."
    provider = FakeProvider(
        {QUESTION: ANSWER, other: "SELECT Name FROM Genre"},
        schedules={QUESTION: [FakeMode.TRANSIENT_ERROR, FakeMode.CORRECT]},
    )

    assert complete(provider, request_for(other)).text == "SELECT Name FROM Genre"
    with pytest.raises(Transient):
        complete(provider)
    assert complete(provider).text == ANSWER


def test_equal_providers_give_equal_results() -> None:
    first = complete(FakeProvider({QUESTION: ANSWER}))
    second = complete(FakeProvider({QUESTION: ANSWER}))
    assert first == second


def test_concurrent_calls_are_deterministic() -> None:
    questions = [f"question {index}" for index in range(20)]
    provider = FakeProvider(
        {question: f"SELECT {index}" for index, question in enumerate(questions)}
    )

    async def run_all() -> list[Completion]:
        return await asyncio.gather(*(provider.complete(request_for(q), SPEC) for q in questions))

    texts = [completion.text for completion in asyncio.run(run_all())]
    assert texts == [f"SELECT {index}" for index in range(20)]


def test_unknown_question_is_fatal() -> None:
    with pytest.raises(Fatal):
        complete(FakeProvider({}))


def test_last_message_must_come_from_the_user() -> None:
    request = Request(
        system="s",
        messages=(Message(role="user", content=QUESTION), Message(role="assistant", content="x")),
    )
    with pytest.raises(Fatal):
        complete(FakeProvider({QUESTION: ANSWER}), request)
