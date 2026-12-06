"""``generate_json``: the single interface the pipeline uses to talk to an LLM (CLAUDE.md 8).

Features: on-disk cache keyed by input hash; retry with backoff on 429/5xx; hard per-day
ceiling; every request logged to the usage tracker; Pydantic validation with up to 2 repair
retries. If the ceiling is hit the call raises ``QuotaExceededError`` so the run stops cleanly.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from radar.llm.base import (
    InvalidLLMOutputError,
    LLMRequestError,
    Provider,
    QuotaExceededError,
    QuotaNotConfiguredError,
    RateLimitError,
    TransientError,
)
from radar.usage import DailyQuota, UsageTracker

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

MAX_REPAIR_RETRIES = 2
MAX_TRANSPORT_RETRIES = 4
BACKOFF_BASE_SECONDS = 2.0
MAX_BACKOFF_SECONDS = 60.0

_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class DiskCache:
    """JSON-file cache: ``{root}/{key[:2]}/{key}.json``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> str | None:
        path = self._path(key)
        return path.read_text(encoding="utf-8") if path.exists() else None

    def set(self, key: str, value: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(value, encoding="utf-8")
        tmp.replace(path)


class NullCache:
    def get(self, key: str) -> str | None:
        return None

    def set(self, key: str, value: str) -> None:
        return None


def _sha(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()


def parse_json_output(text: str, schema: type[T]) -> T:
    """Parse model text into ``schema``. Tolerates a surrounding ```json fence only."""
    stripped = text.strip()
    m = _FENCE_RE.match(stripped)
    if m:
        stripped = m.group(1)
    return schema.model_validate(json.loads(stripped))


class LLMClient:
    """Provider-agnostic JSON generation with caching, quotas and repair retries."""

    def __init__(
        self,
        provider: Provider,
        *,
        default_model: str,
        usage: UsageTracker,
        daily_limit: int | None,
        cache: DiskCache | NullCache | None = None,
        sleep: Callable[[float], None] = time.sleep,
        min_interval: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not default_model:
            raise LLMRequestError("LLM_MODEL is not set; choose a free-tier or local model")
        if provider.metered and not daily_limit:
            raise QuotaNotConfiguredError(
                f"no daily request ceiling configured for {provider.name}; set "
                "LLM_DAILY_REQUEST_LIMIT from the limit verified in docs/quotas.md"
            )
        self.provider = provider
        self.default_model = default_model
        self.usage = usage
        self.quota = DailyQuota(provider.name, daily_limit if provider.metered else None, usage)
        self.cache = cache or NullCache()
        self._sleep = sleep
        self._clock = clock
        self._min_interval = min_interval
        self._last_request: float | None = None
        self.requests_made = 0
        self.cache_hits = 0

    def generate_json(
        self,
        prompt: str,
        schema: type[T],
        *,
        model: str | None = None,
        temperature: float = 0.0,
        cache_key: str | None = None,
    ) -> T:
        """Return ``schema`` parsed from the model's JSON answer to ``prompt``.

        ``cache_key``: caller-defined identity of the input (e.g. file hash + field group +
        prompt version + page selection). Provider, model and schema are always added.
        Raises QuotaExceededError, InvalidLLMOutputError or LLMRequestError.
        """
        model = model or self.default_model
        schema_sig = json.dumps(schema.model_json_schema(), sort_keys=True)
        key = _sha(
            self.provider.name,
            model,
            repr(temperature),
            schema.__name__,
            schema_sig,
            cache_key if cache_key is not None else prompt,
        )
        cached = self.cache.get(key)
        if cached is not None:
            try:
                result = schema.model_validate_json(cached)
                self.cache_hits += 1
                return result
            except ValidationError:
                log.warning("discarding invalid cache entry %s", key[:12])

        attempt_prompt = prompt
        last_error = ""
        for attempt in range(MAX_REPAIR_RETRIES + 1):
            text = self._request(attempt_prompt, model, temperature)
            try:
                result = parse_json_output(text, schema)
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = str(exc)[:1500]
                self.usage.record(
                    self.provider.name,
                    status="invalid_output",
                    model=model,
                    endpoint="repair_pending",
                )
                log.info("invalid LLM output (attempt %d): %s", attempt + 1, last_error[:200])
                attempt_prompt = (
                    f"{prompt}\n\nYour previous answer was invalid:\n{last_error}\n"
                    "Return ONLY corrected JSON that matches the schema. No prose, no fences."
                )
                continue
            self.cache.set(key, result.model_dump_json())
            return result
        raise InvalidLLMOutputError(
            f"output failed schema {schema.__name__} after {MAX_REPAIR_RETRIES} repair "
            f"retries: {last_error[:300]}"
        )

    def _request(self, prompt: str, model: str, temperature: float) -> str:
        for attempt in range(MAX_TRANSPORT_RETRIES + 1):
            if self.quota.exhausted():
                self.usage.record(self.provider.name, status="blocked_quota", model=model)
                raise QuotaExceededError(
                    f"daily ceiling of {self.quota.limit} requests reached for "
                    f"{self.provider.name}; stopping. Resume tomorrow."
                )
            self._pace()
            try:
                self.requests_made += 1
                resp = self.provider.complete(prompt, model=model, temperature=temperature)
            except RateLimitError as exc:
                self.usage.record(self.provider.name, status="rate_limited", model=model)
                if attempt == MAX_TRANSPORT_RETRIES:
                    raise
                self._sleep(self._backoff(attempt, exc.retry_after))
                continue
            except TransientError:
                self.usage.record(self.provider.name, status="error", model=model)
                if attempt == MAX_TRANSPORT_RETRIES:
                    raise
                self._sleep(self._backoff(attempt, None))
                continue
            except LLMRequestError:
                self.usage.record(self.provider.name, status="request_error", model=model)
                raise
            self.usage.record(
                self.provider.name,
                status="ok",
                model=model,
                input_tokens=resp.input_tokens,
                output_tokens=resp.output_tokens,
            )
            return resp.text
        raise TransientError("unreachable")  # pragma: no cover

    def _pace(self) -> None:
        """Keep at least ``min_interval`` seconds between requests (free-tier RPM)."""
        if self._min_interval > 0 and self._last_request is not None:
            wait = self._min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    @staticmethod
    def _backoff(attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, MAX_BACKOFF_SECONDS)
        return float(min(BACKOFF_BASE_SECONDS * (2**attempt), MAX_BACKOFF_SECONDS))
