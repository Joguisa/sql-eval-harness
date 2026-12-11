from collections import Counter
from collections.abc import Mapping, Sequence
from enum import StrEnum

from evalh.models import Completion, ModelSpec, Request, Usage
from evalh.providers.base import Fatal, ProviderTimeout, RateLimited, Transient

INVALID_SQL = "SELECT FROM WHERE"
INVENTED_IDENTIFIERS_SQL = "SELECT phantom_column FROM phantom_table"


class FakeMode(StrEnum):
    """How the fake provider answers a call."""

    CORRECT = "correct"
    INVALID_SQL = "invalid_sql"
    INVENTED_IDENTIFIERS = "invented_identifiers"
    TIMEOUT = "timeout"
    TRANSIENT_ERROR = "transient_error"
    RATE_LIMIT = "rate_limit"


class FakeProvider:
    """A deterministic provider for tests and CI; it never touches the network.

    `answers` maps the text of the last user message to the correct response. `schedules` maps
    the same text to the modes of successive attempts of one call; the last mode repeats.
    """

    def __init__(
        self,
        answers: Mapping[str, str],
        *,
        mode: FakeMode = FakeMode.CORRECT,
        schedules: Mapping[str, Sequence[FakeMode]] | None = None,
        retry_after_s: float = 1.0,
    ) -> None:
        self._answers = dict(answers)
        self._mode = mode
        self._schedules = {question: tuple(modes) for question, modes in (schedules or {}).items()}
        self._retry_after_s = retry_after_s
        # Attempts are counted per exact call, so concurrent calls get the same modes in any order.
        self._attempts: Counter[str] = Counter()

    async def complete(self, request: Request, spec: ModelSpec) -> Completion:
        """Answer request according to the mode of this attempt."""
        question = _question(request)
        call_key = request.model_dump_json() + spec.model_dump_json()
        self._attempts[call_key] += 1
        attempt = self._attempts[call_key]
        mode = self._mode_for(question, attempt)
        if mode is FakeMode.TIMEOUT:
            raise ProviderTimeout("fake provider: simulated timeout")
        if mode is FakeMode.TRANSIENT_ERROR:
            raise Transient("fake provider: simulated transient error")
        if mode is FakeMode.RATE_LIMIT:
            raise RateLimited("fake provider: simulated rate limit", self._retry_after_s)
        text = self._text_for(question, mode)
        return Completion(
            text=text,
            usage=Usage(input_tokens=_input_tokens(request), output_tokens=len(text.split())),
            latency_s=0.0,
            stop_reason="end_turn",
            raw={"mode": mode.value},
            provider_meta={"attempt": attempt},
        )

    def _mode_for(self, question: str, attempt: int) -> FakeMode:
        schedule = self._schedules.get(question)
        if not schedule:
            return self._mode
        return schedule[min(attempt, len(schedule)) - 1]

    def _text_for(self, question: str, mode: FakeMode) -> str:
        if mode is FakeMode.INVALID_SQL:
            return INVALID_SQL
        if mode is FakeMode.INVENTED_IDENTIFIERS:
            return INVENTED_IDENTIFIERS_SQL
        if question not in self._answers:
            raise Fatal("fake provider: no scripted answer for this question")
        return self._answers[question]


class FakeTokenCounter:
    """Counts input tokens exactly as `FakeProvider` reports them, for estimates in tests."""

    async def count_input_tokens(self, request: Request, spec: ModelSpec) -> int:
        """Return the input tokens the fake provider would report for request."""
        return _input_tokens(request)


def _question(request: Request) -> str:
    last = request.messages[-1]
    if last.role != "user":
        raise Fatal("fake provider: the last message must come from the user")
    return last.content


def _input_tokens(request: Request) -> int:
    texts = [request.system, *(message.content for message in request.messages)]
    return sum(len(text.split()) for text in texts)
