"""Test doubles: scripted LLM provider, fake HTTP session, evidence builders."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from radar.evidence import FieldEvidence, SignalRecord
from radar.llm.base import LLMResponse

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


class FakeProvider:
    """Provider whose answers come from a list (or a function of the prompt)."""

    name = "fake"
    metered = True

    def __init__(self, answers: list[Any] | Callable[[str], Any]) -> None:
        self.answers = answers
        self.prompts: list[str] = []

    def complete(self, prompt: str, *, model: str, temperature: float) -> LLMResponse:
        self.prompts.append(prompt)
        if callable(self.answers):
            answer = self.answers(prompt)
        else:
            if not self.answers:
                raise AssertionError("FakeProvider ran out of answers")
            answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return LLMResponse(text, 10, 5)


@dataclass
class FakeResponse:
    status_code: int = 200
    payload: Any = None
    text_body: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    raw: bytes | None = None

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    @property
    def text(self) -> str:
        if self.payload is not None and not self.text_body:
            return json.dumps(self.payload)
        return self.text_body

    @property
    def content(self) -> bytes:
        if self.raw is not None:
            return self.raw
        return self.text.encode("utf-8")

    def json(self) -> Any:
        if self.payload is None:
            return json.loads(self.text_body)
        return self.payload

    def iter_content(self, size: int) -> Any:
        data = self.content
        for i in range(0, len(data), size):
            yield data[i : i + size]


class FakeSession:
    """Routes requests to a handler ``(method, url, kwargs) -> FakeResponse``."""

    def __init__(self, handler: Callable[[str, str, dict[str, Any]], FakeResponse]) -> None:
        self.handler = handler
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kw: Any) -> FakeResponse:
        self.calls.append((method, url, kw))
        return self.handler(method, url, kw)

    def get(self, url: str, **kw: Any) -> FakeResponse:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw: Any) -> FakeResponse:
        return self.request("POST", url, **kw)


def ev(
    name: str,
    status: str = "found",
    value: str | None = None,
    numeric: str | float | int | None = None,
    *,
    unit: str | None = None,
    page: int | None = 1,
    quote: str | None = None,
    validated: bool = True,
    id: int | None = None,
) -> FieldEvidence:
    return FieldEvidence(
        field_name=name,
        status=status,
        value=value if status in ("found", "ambiguous") else None,
        value_numeric=Decimal(str(numeric)) if numeric is not None else None,
        unit=unit,
        page=page if status in ("found", "ambiguous") else None,
        quote=quote if quote is not None else (value if status == "found" else None),
        validated=validated,
        id=id,
    )


def evmap(*items: FieldEvidence) -> dict[str, FieldEvidence]:
    return {e.field_name: e for e in items}


def signal(
    signal_type: str,
    *,
    days_old: float = 0,
    confidence: float | None = 1.0,
    id: int | None = 1,
    title: str = "Signal",
    now: datetime = NOW,
) -> SignalRecord:
    from datetime import timedelta

    when = now - timedelta(days=days_old)
    return SignalRecord(
        id=id,
        signal_type=signal_type,
        llm_confidence=confidence,
        published_at=when,
        detected_at=when,
        title=title,
    )
