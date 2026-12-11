"""The Anthropic adapter: one Messages API call per completion, errors mapped (ADR 0019)."""

import os
import time
from collections.abc import Callable
from typing import Literal, cast

import anthropic
import httpx2
from anthropic.types import (
    AssistantMessageParam,
    MessageParam,
    OutputConfigParam,
    ThinkingConfigParam,
    UserMessageParam,
)
from pydantic import SecretStr

from evalh.models import Completion, ModelSpec, Request, Usage
from evalh.providers.base import (
    ContentRefused,
    Fatal,
    ProviderError,
    ProviderTimeout,
    RateLimited,
    Transient,
)

ANTHROPIC_BASE_URL = "https://api.anthropic.com"
CUSTOM_HEADERS_VARIABLE = "ANTHROPIC_CUSTOM_HEADERS"
type Effort = Literal["low", "medium", "high", "xhigh", "max"]
_EFFORTS: frozenset[str] = frozenset({"low", "medium", "high", "xhigh", "max"})
_THINKING: frozenset[str] = frozenset({"adaptive", "disabled"})
_PARAMS: frozenset[str] = frozenset({"effort", "thinking"})


class AnthropicProvider:
    """Calls Claude through the official SDK with the key given, never one from the environment.

    The SDK's own retries are off: the runner retries by error class (ADR 0017).
    """

    def __init__(
        self,
        api_key: SecretStr,
        *,
        base_url: str = ANTHROPIC_BASE_URL,
        timeout_s: float = 120.0,
        http_client: httpx2.AsyncClient | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        key = api_key.get_secret_value()
        if not key:
            raise ValueError("an Anthropic API key is required; set EVALH_ANTHROPIC_API_KEY")
        # The SDK merges this variable into every request after the credential headers, so it
        # could replace the key; no constructor argument turns it off (ADR 0019).
        if CUSTOM_HEADERS_VARIABLE in os.environ:
            raise ValueError(f"unset {CUSTOM_HEADERS_VARIABLE}: it would change every request")
        # An explicit key and base URL keep ANTHROPIC_API_KEY, profiles, and ANTHROPIC_BASE_URL
        # out of the resolution, so the harness never bills a credential it was not given.
        self._client = anthropic.AsyncAnthropic(
            api_key=key,
            base_url=base_url,
            max_retries=0,
            timeout=timeout_s,
            http_client=http_client,
        )
        self._monotonic = monotonic

    async def complete(self, request: Request, spec: ModelSpec) -> Completion:
        """Return Claude's answer to request, or raise a `ProviderError` subclass."""
        _require_supported(request, spec)
        started = self._monotonic()
        try:
            message = await self._client.messages.create(
                model=spec.model,
                max_tokens=spec.max_tokens,
                system=request.system,
                messages=_messages(request),
                output_config=_output_config(spec),
                thinking=_thinking(spec),
            )
        except anthropic.AnthropicError as error:
            raise _mapped(error) from error
        latency = self._monotonic() - started
        if message.stop_reason == "refusal":
            category = message.stop_details.category if message.stop_details else None
            raise ContentRefused(f"the model declined the request (category: {category})")
        usage = message.usage
        return Completion(
            text="".join(block.text for block in message.content if block.type == "text"),
            usage=Usage(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_tokens=usage.cache_read_input_tokens or 0,
                cache_write_tokens=usage.cache_creation_input_tokens or 0,
            ),
            latency_s=max(latency, 0.0),
            stop_reason=message.stop_reason or "unknown",
            raw=message.model_dump(mode="json"),
            provider_meta={"message_id": message.id, "served_model": message.model},
        )

    async def count_input_tokens(self, request: Request, spec: ModelSpec) -> int:
        """Count input tokens with the free `count_tokens` endpoint (needs the key)."""
        _require_supported(request, spec)
        try:
            counted = await self._client.messages.count_tokens(
                model=spec.model,
                system=request.system,
                messages=_messages(request),
                output_config=_output_config(spec),
                thinking=_thinking(spec),
            )
        except anthropic.AnthropicError as error:
            raise _mapped(error) from error
        return counted.input_tokens

    async def aclose(self) -> None:
        """Close the underlying HTTP connections."""
        await self._client.close()


def _require_supported(request: Request, spec: ModelSpec) -> None:
    # API version 2026-10-21 rejects every sampling parameter, so a nonzero temperature cannot be
    # honored; zero is the harness default and means the API's own sampling (ADR 0019).
    if spec.temperature != 0.0:
        raise Fatal("the Anthropic API no longer accepts temperature; leave it at 0")
    unknown = sorted(set(spec.params) - _PARAMS)
    if unknown:
        raise Fatal(f"unsupported Anthropic parameters: {', '.join(unknown)}")
    if request.schema_for_structured_output is not None or request.cache_prefix_len is not None:
        raise Fatal("structured output and prompt caching are not supported by this adapter yet")


def _messages(request: Request) -> list[MessageParam]:
    converted: list[MessageParam] = []
    for message in request.messages:
        if message.role == "user":
            converted.append(UserMessageParam(role="user", content=message.content))
        else:
            converted.append(AssistantMessageParam(role="assistant", content=message.content))
    return converted


def _output_config(spec: ModelSpec) -> OutputConfigParam | anthropic.Omit:
    effort = spec.params.get("effort")
    if effort is None:
        return anthropic.omit
    if not isinstance(effort, str) or effort not in _EFFORTS:
        raise Fatal(f"effort must be one of {sorted(_EFFORTS)}")
    return {"effort": cast(Effort, effort)}


def _thinking(spec: ModelSpec) -> ThinkingConfigParam | anthropic.Omit:
    thinking = spec.params.get("thinking")
    if thinking is None:
        return anthropic.omit
    if thinking == "adaptive":
        return {"type": "adaptive"}
    if thinking == "disabled":
        return {"type": "disabled"}
    raise Fatal(f"thinking must be one of {sorted(_THINKING)}")


def _mapped(error: anthropic.AnthropicError) -> ProviderError:
    if isinstance(error, anthropic.RateLimitError):
        return RateLimited(_describe(error), _retry_after_s(error.response))
    if isinstance(error, anthropic.APITimeoutError | anthropic.RequestTimeoutError):
        return ProviderTimeout(_describe(error))
    if isinstance(error, anthropic.APIConnectionError | anthropic.InternalServerError):
        return Transient(_describe(error))
    return Fatal(_describe(error))


def _describe(error: anthropic.AnthropicError) -> str:
    status = getattr(error, "status_code", None)
    prefix = f"Anthropic API error {status}" if status is not None else "Anthropic client error"
    return f"{prefix}: {type(error).__name__}"


def _retry_after_s(response: httpx2.Response) -> float | None:
    milliseconds = response.headers.get("retry-after-ms")
    seconds = response.headers.get("retry-after")
    try:
        if milliseconds is not None:
            return float(milliseconds) / 1000
        if seconds is not None:
            return float(seconds)
    except ValueError:
        return None
    return None
