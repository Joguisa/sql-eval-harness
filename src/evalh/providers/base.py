from typing import Protocol

from evalh.models import Completion, ModelSpec, Request


class ProviderError(Exception):
    """Base of every error a provider raises; the runner decides on retries by subclass."""


class RateLimited(ProviderError):
    """The provider throttled the call; retry after the given delay when it is known."""

    def __init__(self, message: str, retry_after_s: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s


class Transient(ProviderError):
    """A temporary failure that a retry with backoff may resolve."""


class ProviderTimeout(Transient):
    """The call did not complete in time."""


class Fatal(ProviderError):
    """A failure that a retry cannot resolve, such as an invalid request or credential."""


class ContentRefused(ProviderError):
    """The model declined to answer the request."""


class ModelProvider(Protocol):
    """A source of completions: an API, a local server, or a deterministic fake."""

    async def complete(self, request: Request, spec: ModelSpec) -> Completion:
        """Return the completion for request, or raise a ProviderError subclass."""
        ...
