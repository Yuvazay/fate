"""Provider interface and error types for the LLM wrapper."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class LLMError(RuntimeError):
    """Base class for LLM wrapper errors."""


class RateLimitError(LLMError):
    """HTTP 429 from the provider. ``retry_after`` is seconds, if the provider sent it."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TransientError(LLMError):
    """5xx or network error: safe to retry with backoff."""


class LLMRequestError(LLMError):
    """Non-retryable request error (4xx other than 429, bad config)."""


class QuotaExceededError(LLMError):
    """Our own hard daily ceiling was reached. The run must stop cleanly and resume later."""


class QuotaNotConfiguredError(LLMError):
    """No daily ceiling configured for a metered free-tier API; we refuse to call it."""


class InvalidLLMOutputError(LLMError):
    """The model output never validated against the schema, even after repair retries."""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


class Provider(Protocol):
    """A free-tier or local model provider."""

    name: str
    metered: bool  # True for hosted free tiers with daily quotas; False for local Ollama

    def complete(self, prompt: str, *, model: str, temperature: float) -> LLMResponse:
        """Return the model's JSON text for ``prompt``. Raise the errors above on failure."""
        ...
