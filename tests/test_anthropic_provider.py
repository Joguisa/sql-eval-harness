import asyncio
import io
import json
import logging
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest
from pydantic import JsonValue, SecretStr

from evalh.logging_setup import configure_logging
from evalh.models import Completion, Message, ModelSpec, Request
from evalh.providers.anthropic_provider import AnthropicProvider
from evalh.providers.base import (
    ContentRefused,
    Fatal,
    ModelProvider,
    ProviderError,
    ProviderTimeout,
    RateLimited,
    Transient,
)
from evalh.runner.estimate import TokenCounter

# Built at run time so that no key-shaped literal sits in the repository.
PLANTED = "-".join(("evalh", "planted", "anthropic", "key", "5f0c2a9d71"))
SPEC = ModelSpec(provider="anthropic", model="claude-haiku-5-5", max_tokens=256)
REQUEST = Request(
    system="Answer with one SQLite query.",
    messages=(Message(role="user", content="How many artists are there?"),),
)

type Handler = Callable[[httpx2.Request], httpx2.Response]


def message_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "msg_test_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": [{"type": "text", "text": "SELECT COUNT(*) FROM Artist"}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 21,
            "output_tokens": 9,
            "cache_read_input_tokens": 3,
            "cache_creation_input_tokens": 0,
        },
    }
    body.update(overrides)
    return body


def error_body(kind: str) -> dict[str, Any]:
    return {"type": "error", "error": {"type": kind, "message": "simulated"}}


class Transport:
    """A fake HTTP transport that records requests and answers from a handler."""

    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx2.Request] = []
        self._handler = handler

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self._handler(request)

    def body(self, index: int = -1) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.requests[index].content)
        return loaded


def provider_with(handler: Handler) -> tuple[AnthropicProvider, Transport]:
    transport = Transport(handler)
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(transport))
    return AnthropicProvider(SecretStr(PLANTED), http_client=client), transport


def complete(provider: AnthropicProvider, spec: ModelSpec = SPEC) -> Completion:
    return asyncio.run(provider.complete(REQUEST, spec))


def test_it_satisfies_the_provider_and_counter_protocols() -> None:
    provider, _ = provider_with(lambda request: httpx2.Response(200, json=message_body()))
    as_provider: ModelProvider = provider
    as_counter: TokenCounter = provider
    assert callable(as_provider.complete)
    assert callable(as_counter.count_input_tokens)


def test_a_completion_maps_text_usage_and_metadata() -> None:
    provider, transport = provider_with(lambda request: httpx2.Response(200, json=message_body()))

    completion = complete(provider)

    assert completion.text == "SELECT COUNT(*) FROM Artist"
    assert completion.usage.input_tokens == 21
    assert completion.usage.output_tokens == 9
    assert completion.usage.cache_read_tokens == 3
    assert completion.stop_reason == "end_turn"
    assert completion.provider_meta == {
        "message_id": "msg_test_1",
        "served_model": "claude-haiku-5-5",
    }
    assert completion.raw["id"] == "msg_test_1"
    assert len(transport.requests) == 1


def test_the_request_carries_the_given_key_and_no_sampling_parameters() -> None:
    provider, transport = provider_with(lambda request: httpx2.Response(200, json=message_body()))
    spec = ModelSpec(
        provider="anthropic",
        model="claude-haiku-5-5",
        max_tokens=128,
        params={"effort": "low", "thinking": "adaptive"},
    )

    complete(provider, spec)

    sent = transport.requests[0]
    assert sent.headers["authorization"] == f"Bearer {PLANTED}"
    assert str(sent.url) == "https://api.anthropic.com/v1/messages"
    body = transport.body()
    assert body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == 128
    assert body["system"] == REQUEST.system
    assert body["messages"] == [{"role": "user", "content": "How many artists are there?"}]
    assert body["output_config"] == {"effort": "low"}
    assert body["thinking"] == {"type": "adaptive"}
    assert "temperature" not in body


def test_text_blocks_are_joined_and_other_blocks_ignored() -> None:
    content: list[JsonValue] = [
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "text", "text": "SELECT "},
        {"type": "text", "text": "1"},
    ]
    provider, _ = provider_with(
        lambda request: httpx2.Response(200, json=message_body(content=content))
    )
    assert complete(provider).text == "SELECT 1"


def test_a_refusal_raises_content_refused_with_its_category() -> None:
    refusal = message_body(
        content=[],
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": None},
    )
    provider, _ = provider_with(lambda request: httpx2.Response(200, json=refusal))
    with pytest.raises(ContentRefused, match="cyber"):
        complete(provider)


@pytest.mark.parametrize(
    ("status", "kind", "expected"),
    [
        (500, "api_error", Transient),
        (529, "overloaded_error", Transient),
        (503, "api_error", Transient),
        (408, "timeout_error", ProviderTimeout),
        (400, "invalid_request_error", Fatal),
        (401, "authentication_error", Fatal),
        (403, "permission_error", Fatal),
        (404, "not_found_error", Fatal),
    ],
)
def test_status_errors_map_to_the_error_classes(
    status: int, kind: str, expected: type[ProviderError]
) -> None:
    provider, transport = provider_with(
        lambda request: httpx2.Response(status, json=error_body(kind))
    )
    with pytest.raises(expected) as raised:
        complete(provider)
    assert type(raised.value) is expected
    # The SDK must not retry on its own; the runner does (ADR 0017).
    assert len(transport.requests) == 1


@pytest.mark.parametrize(
    ("headers", "retry_after"),
    [({"retry-after": "7"}, 7.0), ({"retry-after-ms": "1500"}, 1.5), ({}, None)],
)
def test_rate_limits_carry_the_retry_after_delay(
    headers: dict[str, str], retry_after: float | None
) -> None:
    provider, _ = provider_with(
        lambda request: httpx2.Response(429, json=error_body("rate_limit_error"), headers=headers)
    )
    with pytest.raises(RateLimited) as raised:
        complete(provider)
    assert raised.value.retry_after_s == retry_after


def test_connection_failures_and_timeouts_are_retryable() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    def stall(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("stalled", request=request)

    with pytest.raises(Transient) as connection:
        complete(provider_with(refuse)[0])
    assert type(connection.value) is Transient
    with pytest.raises(ProviderTimeout):
        complete(provider_with(stall)[0])


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        (ModelSpec(provider="anthropic", model="m", temperature=0.7), "temperature"),
        (ModelSpec(provider="anthropic", model="m", params={"top_k": 5}), "top_k"),
        (ModelSpec(provider="anthropic", model="m", params={"effort": "extreme"}), "effort"),
        (ModelSpec(provider="anthropic", model="m", params={"thinking": "on"}), "thinking"),
    ],
)
def test_unsupported_settings_fail_before_any_call(spec: ModelSpec, message: str) -> None:
    provider, transport = provider_with(lambda request: httpx2.Response(200, json=message_body()))
    with pytest.raises(Fatal, match=message):
        complete(provider, spec)
    assert transport.requests == []


def test_structured_output_and_prompt_caching_are_refused_for_now() -> None:
    provider, transport = provider_with(lambda request: httpx2.Response(200, json=message_body()))
    request = REQUEST.model_copy(update={"cache_prefix_len": 10})
    with pytest.raises(Fatal, match="not supported"):
        asyncio.run(provider.complete(request, SPEC))
    assert transport.requests == []


def test_token_counting_uses_the_count_endpoint() -> None:
    provider, transport = provider_with(
        lambda request: httpx2.Response(200, json={"input_tokens": 42})
    )

    counted = asyncio.run(provider.count_input_tokens(REQUEST, SPEC))

    assert counted == 42
    assert str(transport.requests[0].url) == "https://api.anthropic.com/v1/messages/count_tokens"
    assert "max_tokens" not in transport.body()


def test_token_counting_errors_are_mapped() -> None:
    provider, _ = provider_with(
        lambda request: httpx2.Response(429, json=error_body("rate_limit_error"))
    )
    with pytest.raises(RateLimited):
        asyncio.run(provider.count_input_tokens(REQUEST, SPEC))


def test_a_missing_key_is_refused() -> None:
    with pytest.raises(ValueError, match="EVALH_ANTHROPIC_API_KEY"):
        AnthropicProvider(SecretStr(""))


def test_closing_releases_the_client() -> None:
    provider, _ = provider_with(lambda request: httpx2.Response(200, json=message_body()))
    asyncio.run(provider.aclose())


@pytest.fixture
def root_logging() -> Iterator[None]:
    root = logging.getLogger()
    level = root.level
    noisy = [logging.getLogger(name) for name in ("anthropic", "httpx2", "httpcore")]
    levels = [logger.level for logger in noisy]
    for logger in noisy:
        logger.setLevel(logging.DEBUG)
    yield
    for handler in list(root.handlers):
        if type(handler).__module__ == "evalh.logging_setup":
            root.removeHandler(handler)
    root.setLevel(level)
    for logger, previous in zip(noisy, levels, strict=True):
        logger.setLevel(previous)


def test_the_key_never_reaches_the_logs(root_logging: None) -> None:
    stream = io.StringIO()
    configure_logging(level=logging.DEBUG, stream=stream, secrets=[PLANTED])
    responses = iter(
        [
            httpx2.Response(200, json=message_body()),
            httpx2.Response(401, json=error_body("authentication_error")),
            httpx2.Response(429, json=error_body("rate_limit_error")),
        ]
    )
    provider, transport = provider_with(lambda request: next(responses))
    logger = logging.getLogger("evalh.test")

    complete(provider)
    for _ in range(2):
        try:
            complete(provider)
        except ProviderError:
            logger.exception("provider call failed")

    output = stream.getvalue()
    assert all(PLANTED in sent.headers["authorization"] for sent in transport.requests)
    assert "provider call failed" in output
    # The SDK's own debug records went through the redacting handler too.
    assert '"logger": "anthropic._base_client"' in output
    assert PLANTED not in output


def test_assistant_turns_and_disabled_thinking_are_sent() -> None:
    provider, transport = provider_with(lambda request: httpx2.Response(200, json=message_body()))
    request = Request(
        system="",
        messages=(
            Message(role="user", content="Q1"),
            Message(role="assistant", content="A1"),
            Message(role="user", content="Q2"),
        ),
    )
    spec = SPEC.model_copy(update={"params": {"thinking": "disabled"}})

    asyncio.run(provider.complete(request, spec))

    body = transport.body()
    assert [message["role"] for message in body["messages"]] == ["user", "assistant", "user"]
    assert body["thinking"] == {"type": "disabled"}
    assert "output_config" not in body


def test_a_malformed_retry_after_is_ignored() -> None:
    provider, _ = provider_with(
        lambda request: httpx2.Response(
            429, json=error_body("rate_limit_error"), headers={"retry-after": "soon"}
        )
    )
    with pytest.raises(RateLimited) as raised:
        complete(provider)
    assert raised.value.retry_after_s is None


def test_ambient_credentials_and_endpoints_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    # ANTHROPIC_API_KEY itself is never set, even in tests (project rule 1); the variables below
    # take the same resolution path in the SDK.
    decoy = "-".join(("decoy", "token", "a1b2c3"))
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", decoy)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://decoy.invalid")
    provider, transport = provider_with(lambda request: httpx2.Response(200, json=message_body()))

    complete(provider)

    sent = transport.requests[0]
    assert sent.url.host == "api.anthropic.com"
    assert sent.headers["authorization"] == f"Bearer {PLANTED}"
    assert all(decoy not in value for value in sent.headers.values())


def test_custom_headers_from_the_environment_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "Authorization: Bearer other")
    with pytest.raises(ValueError, match="ANTHROPIC_CUSTOM_HEADERS"):
        AnthropicProvider(SecretStr(PLANTED))
