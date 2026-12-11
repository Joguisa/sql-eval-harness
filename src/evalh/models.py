from enum import StrEnum
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, model_validator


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


class Difficulty(StrEnum):
    """How hard a case is, for stratified reporting."""

    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"
    EXTRA = "extra"


class Case(_Frozen):
    """One question of a suite, with its reference answer when it has one."""

    id: str = Field(min_length=1)
    db_id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    gold_sql: str | None
    answerable: bool
    difficulty: Difficulty
    tags: tuple[str, ...] = ()
    order_matters: bool = False
    notes: str = ""

    @model_validator(mode="after")
    def _gold_sql_matches_answerability(self) -> Self:
        if self.answerable != (self.gold_sql is not None):
            raise ValueError("gold_sql is required for answerable cases and forbidden otherwise")
        return self


class Variant(_Frozen):
    """The experimental axes, other than the model, that shape a request."""

    prompt_version: str = Field(default="v1", min_length=1)
    schema_variant: str = Field(default="original", min_length=1)
    output_mode: str = Field(default="plain", min_length=1)
    few_shot: int = Field(default=0, ge=0)


class TrialErrorKind(StrEnum):
    """Why a trial ended without a completion; only terminal outcomes are recorded (ADR 0015)."""

    CONTENT_REFUSED = "content_refused"


class TrialError(_Frozen):
    """The terminal error of a trial."""

    kind: TrialErrorKind
    message: str


class Trial(_Frozen):
    """The recorded outcome of one planned call: a completion or a terminal error."""

    run_id: str = Field(min_length=1)
    trial_key: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    model_key: str = Field(min_length=1)
    variant: Variant
    repetition: int = Field(ge=0)
    completion: Completion | None
    score: dict[str, JsonValue] | None = None
    error: TrialError | None = None
    cost_usd: float = Field(ge=0.0)
    cache_hit: bool
    attempts: int = Field(ge=0)
    completed_at: AwareDatetime

    @model_validator(mode="after")
    def _exactly_one_outcome(self) -> Self:
        if (self.completion is None) == (self.error is None):
            raise ValueError("a trial has either a completion or an error, not both or neither")
        return self


class RunManifest(_Frozen):
    """Everything needed to reproduce a run, recorded when it starts."""

    config_hash: str = Field(min_length=1)
    package_version: str
    git_sha: str | None
    dependency_versions: dict[str, str]
    created_at: AwareDatetime
    platform: str
    python_version: str
    suite_checksum: str | None = None
    db_checksum: str | None = None
    pricing_version: str | None = None
