"""Provider-agnostic LLM wrapper. Use ``build_client`` to get a configured ``LLMClient``."""

from __future__ import annotations

from radar.config import Settings
from radar.llm.base import LLMRequestError, Provider
from radar.llm.client import DiskCache, LLMClient
from radar.llm.providers import GeminiProvider, GroqProvider, OllamaProvider
from radar.usage import UsageTracker


def build_provider(settings: Settings) -> Provider:
    """Instantiate the provider named by ``LLM_PROVIDER`` (never a paid fallback)."""
    if settings.llm_provider == "gemini":
        key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
        return GeminiProvider(key)
    if settings.llm_provider == "groq":
        key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else ""
        return GroqProvider(key)
    if settings.llm_provider == "ollama":
        return OllamaProvider(settings.ollama_base_url)
    raise LLMRequestError(f"unknown LLM_PROVIDER {settings.llm_provider!r}")  # pragma: no cover


def build_client(settings: Settings, usage: UsageTracker) -> LLMClient:
    provider = build_provider(settings)
    return LLMClient(
        provider,
        default_model=settings.llm_model,
        usage=usage,
        daily_limit=settings.llm_daily_request_limit or None,
        cache=DiskCache(settings.llm_cache_dir),
        min_interval=settings.llm_min_interval_seconds,
    )


__all__ = ["LLMClient", "build_client", "build_provider"]
