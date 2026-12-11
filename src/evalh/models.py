from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ModelSpec(_Frozen):
    """Which model to call and with which generation parameters."""

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    temperature: float = Field(default=0.0, ge=0.0)
    max_tokens: int = Field(default=1024, gt=0)
    params: dict[str, JsonValue] = Field(default_factory=dict)


class Message(_Frozen):
    """One turn of the conversation sent to a model."""

    role: Literal["user", "assistant"]
    content: str


class Request(_Frozen):
    """A provider-independent completion request."""

    system: str
    messages: tuple[Message, ...] = Field(min_length=1)
    schema_for_structured_output: dict[str, JsonValue] | None = None
    cache_prefix_len: int | None = Field(default=None, ge=0)


class Usage(_Frozen):
    """Token counts exactly as the provider reported them."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int = Field(default=0, ge=0)
    cache_write_tokens: int = Field(default=0, ge=0)


class Completion(_Frozen):
    """A model's answer to one request, with usage and timing."""

    text: str
    parsed: dict[str, JsonValue] | None = None
    usage: Usage
    latency_s: float = Field(ge=0.0)
    time_to_first_token_s: float | None = Field(default=None, ge=0.0)
    stop_reason: str
    raw: dict[str, JsonValue] = Field(default_factory=dict)
    provider_meta: dict[str, JsonValue] = Field(default_factory=dict)
