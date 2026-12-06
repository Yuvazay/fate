"""Gemini (free tier), Groq (free tier) and local Ollama providers over plain HTTP.

API keys are sent in headers, never in URLs, and never logged. No paid provider exists here,
and nothing falls back to one (CLAUDE.md rule 3).
"""

from __future__ import annotations

from typing import Any

import requests

from radar.llm.base import LLMRequestError, LLMResponse, RateLimitError, TransientError

DEFAULT_TIMEOUT = 120.0


def _retry_after(resp: requests.Response) -> float | None:
    value = resp.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _post_json(
    session: requests.Session,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    try:
        resp = session.post(url, json=payload, headers=headers, timeout=timeout)
    except (requests.ConnectionError, requests.Timeout) as exc:
        raise TransientError(f"network error: {type(exc).__name__}") from exc
    if resp.status_code == 429:
        raise RateLimitError("rate limited (429)", retry_after=_retry_after(resp))
    if resp.status_code >= 500:
        raise TransientError(f"server error {resp.status_code}")
    if resp.status_code >= 400:
        # Body may echo the request; keep it short and never include headers.
        raise LLMRequestError(f"request failed {resp.status_code}: {resp.text[:200]}")
    try:
        data: dict[str, Any] = resp.json()
    except ValueError as exc:
        raise TransientError("provider returned non-JSON body") from exc
    return data


class GeminiProvider:
    name = "gemini"
    metered = True
    base_url = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: str,
        session: requests.Session | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        if not api_key:
            raise LLMRequestError("GEMINI_API_KEY is not set")
        self._key = api_key
        self._session = session or requests.Session()
        self._timeout = timeout

    def complete(self, prompt: str, *, model: str, temperature: float) -> LLMResponse:
        data = _post_json(
            self._session,
            f"{self.base_url}/{model}:generateContent",
            {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": temperature,
                    "responseMimeType": "application/json",
                },
            },
            {"x-goog-api-key": self._key, "Content-Type": "application/json"},
            self._timeout,
        )
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError) as exc:
            raise TransientError("unexpected Gemini response shape (blocked or empty)") from exc
        usage = data.get("usageMetadata", {})
        return LLMResponse(text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount"))


class GroqProvider:
    name = "groq"
    metered = True
    url = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(
        self,
        api_key: str,
        session: requests.Session | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        if not api_key:
            raise LLMRequestError("GROQ_API_KEY is not set")
        self._key = api_key
        self._session = session or requests.Session()
        self._timeout = timeout

    def complete(self, prompt: str, *, model: str, temperature: float) -> LLMResponse:
        data = _post_json(
            self._session,
            self.url,
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": temperature,
                "response_format": {"type": "json_object"},
            },
            {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
            self._timeout,
        )
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise TransientError("unexpected Groq response shape") from exc
        usage = data.get("usage", {})
        return LLMResponse(text, usage.get("prompt_tokens"), usage.get("completion_tokens"))


class OllamaProvider:
    name = "ollama"
    metered = False

    def __init__(
        self, base_url: str, session: requests.Session | None = None, timeout: float = 600.0
    ) -> None:
        self._url = base_url.rstrip("/") + "/api/chat"
        self._session = session or requests.Session()
        self._timeout = timeout

    def complete(self, prompt: str, *, model: str, temperature: float) -> LLMResponse:
        data = _post_json(
            self._session,
            self._url,
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
                "options": {"temperature": temperature},
            },
            {"Content-Type": "application/json"},
            self._timeout,
        )
        try:
            text = data["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise TransientError("unexpected Ollama response shape") from exc
        return LLMResponse(text, data.get("prompt_eval_count"), data.get("eval_count"))
