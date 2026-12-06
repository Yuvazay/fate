from pathlib import Path

import pytest
from pydantic import BaseModel

from helpers import FakeProvider, FakeResponse, FakeSession
from radar.config import Settings
from radar.llm import build_client, build_provider
from radar.llm.base import (
    InvalidLLMOutputError,
    LLMRequestError,
    QuotaExceededError,
    QuotaNotConfiguredError,
    RateLimitError,
    TransientError,
)
from radar.llm.client import DiskCache, LLMClient, parse_json_output
from radar.llm.providers import GeminiProvider, GroqProvider, OllamaProvider
from radar.usage import InMemoryUsage


class Answer(BaseModel):
    x: int


def client(
    provider: FakeProvider,
    *,
    limit: int | None = 100,
    cache: object = None,
    usage: InMemoryUsage | None = None,
) -> tuple[LLMClient, list[float], InMemoryUsage]:
    sleeps: list[float] = []
    usage = usage or InMemoryUsage()
    c = LLMClient(
        provider,
        default_model="m",
        usage=usage,
        daily_limit=limit,
        cache=cache,
        sleep=sleeps.append,
    )  # type: ignore[arg-type]
    return c, sleeps, usage


def test_generate_json_ok_and_logs_usage() -> None:
    c, _, usage = client(FakeProvider([{"x": 1}]))
    assert c.generate_json("p", Answer) == Answer(x=1)
    assert [r.status for r in usage.rows] == ["ok"]
    assert usage.rows[0].input_tokens == 10


def test_fenced_json_is_accepted() -> None:
    assert parse_json_output('```json\n{"x": 2}\n```', Answer) == Answer(x=2)


def test_repair_retries_then_success() -> None:
    p = FakeProvider(["not json", {"x": "nope"}, {"x": 3}])
    c, _, usage = client(p)
    assert c.generate_json("p", Answer).x == 3
    assert len(p.prompts) == 3
    assert "previous answer was invalid" in p.prompts[1]
    # invalid_output rows do not count against the ceiling
    assert usage.count_today("fake") == 3


def test_repair_retries_exhausted() -> None:
    c, _, _ = client(FakeProvider(["bad", "bad", "bad"]))
    with pytest.raises(InvalidLLMOutputError):
        c.generate_json("p", Answer)


def test_retry_on_429_uses_retry_after_and_5xx_backoff() -> None:
    p = FakeProvider([RateLimitError("429", retry_after=7), TransientError("500"), {"x": 1}])
    c, sleeps, usage = client(p)
    assert c.generate_json("p", Answer).x == 1
    assert sleeps == [7, 4.0]  # Retry-After honoured; then 2 * 2**1
    assert [r.status for r in usage.rows] == ["rate_limited", "error", "ok"]


def test_transport_retries_exhausted() -> None:
    c, sleeps, _ = client(FakeProvider([TransientError("x")] * 5))
    with pytest.raises(TransientError):
        c.generate_json("p", Answer)
    assert len(sleeps) == 4


def test_request_error_not_retried() -> None:
    c, sleeps, _ = client(FakeProvider([LLMRequestError("400")]))
    with pytest.raises(LLMRequestError):
        c.generate_json("p", Answer)
    assert sleeps == []


def test_daily_ceiling_stops_cleanly() -> None:
    c, _, usage = client(FakeProvider([{"x": 1}, {"x": 2}]), limit=1)
    c.generate_json("a", Answer)
    with pytest.raises(QuotaExceededError):
        c.generate_json("b", Answer)
    assert usage.rows[-1].status == "blocked_quota"


def test_metered_provider_without_ceiling_refused() -> None:
    with pytest.raises(QuotaNotConfiguredError):
        client(FakeProvider([]), limit=None)
    with pytest.raises(QuotaNotConfiguredError):
        client(FakeProvider([]), limit=0)


def test_missing_model_refused() -> None:
    with pytest.raises(LLMRequestError):
        LLMClient(FakeProvider([]), default_model="", usage=InMemoryUsage(), daily_limit=5)


def test_unmetered_provider_has_no_ceiling() -> None:
    p = FakeProvider([{"x": 1}])
    p.metered = False
    c, _, _ = client(p, limit=None)
    assert c.quota.remaining() is None
    assert c.generate_json("p", Answer).x == 1


def test_disk_cache_hit_costs_nothing(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    p = FakeProvider([{"x": 5}])
    c, _, usage = client(p, cache=cache)
    assert c.generate_json("p", Answer, cache_key="k").x == 5
    assert c.generate_json("different prompt", Answer, cache_key="k").x == 5
    assert len(p.prompts) == 1 and c.cache_hits == 1
    assert usage.count_today("fake") == 1
    # a different model is a different cache entry
    p.answers = [{"x": 6}]  # type: ignore[assignment]
    assert c.generate_json("p", Answer, cache_key="k", model="other").x == 6


def test_corrupt_cache_entry_is_ignored(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path)
    p = FakeProvider([{"x": 1}, {"x": 2}])
    c, _, _ = client(p, cache=cache)
    c.generate_json("p", Answer, cache_key="k")
    for f in tmp_path.rglob("*.json"):
        f.write_text('{"y": 1}', encoding="utf-8")
    assert c.generate_json("p", Answer, cache_key="k").x == 2


# ------------------------------------------------------------------ providers -----------


def test_gemini_request_shape_and_key_in_header() -> None:
    seen = {}

    def handler(method: str, url: str, kw: dict) -> FakeResponse:
        seen.update(url=url, **kw)
        return FakeResponse(
            payload={
                "candidates": [{"content": {"parts": [{"text": '{"x":1}'}]}}],
                "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2},
            }
        )

    p = GeminiProvider("secret", session=FakeSession(handler))  # type: ignore[arg-type]
    r = p.complete("hello", model="gm", temperature=0)
    assert r.text == '{"x":1}' and r.input_tokens == 3
    assert "secret" not in seen["url"] and seen["headers"]["x-goog-api-key"] == "secret"
    assert seen["json"]["generationConfig"]["responseMimeType"] == "application/json"


@pytest.mark.parametrize(
    ("status", "exc"),
    [(429, RateLimitError), (503, TransientError), (400, LLMRequestError)],
)
def test_provider_status_mapping(status: int, exc: type[Exception]) -> None:
    s = FakeSession(
        lambda m, u, k: FakeResponse(status, text_body="err", headers={"Retry-After": "3"})
    )
    with pytest.raises(exc) as info:
        GroqProvider("k", session=s).complete("p", model="g", temperature=0)  # type: ignore[arg-type]
    if status == 429:
        assert info.value.retry_after == 3.0  # type: ignore[attr-defined]


def test_groq_and_ollama_parsing() -> None:
    groq = GroqProvider(
        "k",
        session=FakeSession(
            lambda m, u, k: FakeResponse(
                payload={  # type: ignore[arg-type]
                    "choices": [{"message": {"content": "{}"}}],
                    "usage": {"prompt_tokens": 1},
                }
            )
        ),
    )
    assert groq.complete("p", model="g", temperature=0).text == "{}"
    oll = OllamaProvider(
        "http://x/",
        session=FakeSession(
            lambda m, u, k: FakeResponse(
                payload={"message": {"content": "{}"}, "eval_count": 4}  # type: ignore[arg-type]
            )
        ),
    )
    r = oll.complete("p", model="o", temperature=0)
    assert r.text == "{}" and r.output_tokens == 4


def test_unexpected_shape_is_transient() -> None:
    s = FakeSession(lambda m, u, k: FakeResponse(payload={"candidates": []}))
    with pytest.raises(TransientError):
        GeminiProvider("k", session=s).complete("p", model="g", temperature=0)  # type: ignore[arg-type]


def test_missing_keys_refused() -> None:
    with pytest.raises(LLMRequestError):
        GeminiProvider("")
    with pytest.raises(LLMRequestError):
        GroqProvider("")


def test_build_client_from_settings(tmp_path: Path) -> None:
    st = Settings(
        llm_provider="ollama", llm_model="llama3", data_dir=tmp_path, _env_file=None
    )  # type: ignore[call-arg]
    assert isinstance(build_provider(st), OllamaProvider)
    c = build_client(st, InMemoryUsage())
    assert c.quota.limit is None
    st2 = Settings(
        llm_provider="gemini",
        llm_model="g",
        gemini_api_key="k",  # type: ignore[arg-type]
        llm_daily_request_limit=0,
        _env_file=None,
    )  # type: ignore[call-arg]
    with pytest.raises(QuotaNotConfiguredError):
        build_client(st2, InMemoryUsage())


def test_min_interval_paces_requests() -> None:
    t = [100.0]
    sleeps: list[float] = []
    c = LLMClient(
        FakeProvider([{"x": 1}, {"x": 2}]),
        default_model="m",
        usage=InMemoryUsage(),
        daily_limit=10,
        sleep=sleeps.append,
        min_interval=4.0,
        clock=lambda: t[0],
    )
    c.generate_json("a", Answer)
    t[0] += 1.0
    c.generate_json("b", Answer)
    assert sleeps == [3.0]
