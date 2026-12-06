"""API usage tracking: every external call is logged, and daily ceilings are enforced.

``UsageTracker`` is a protocol so tests use the in-memory version and runs use ``api_usage``.
"Today" is the current UTC day; providers that reset on another clock (Gemini resets at
midnight Pacific) are therefore counted conservatively within each UTC day.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from radar.db.models import ApiUsage

# Rows that do not represent a request sent to the provider (the request itself was already
# logged as ok/error/rate_limited), so they must not count against the daily ceiling.
NOT_COUNTED_STATUSES = ("blocked_quota", "cache_hit", "invalid_output")


class UsageTracker(Protocol):
    def count_today(self, provider: str) -> int: ...

    def record(
        self,
        provider: str,
        *,
        status: str,
        model: str | None = None,
        endpoint: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None: ...


@dataclass
class UsageRow:
    provider: str
    status: str
    model: str | None
    endpoint: str | None
    input_tokens: int | None
    output_tokens: int | None
    at: datetime


@dataclass
class InMemoryUsage:
    """Usage tracker for tests and dry runs."""

    rows: list[UsageRow] = field(default_factory=list)
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def count_today(self, provider: str) -> int:
        today = self.clock().date()
        return sum(
            1
            for r in self.rows
            if r.provider == provider
            and r.at.date() == today
            and r.status not in NOT_COUNTED_STATUSES
        )

    def record(
        self,
        provider: str,
        *,
        status: str,
        model: str | None = None,
        endpoint: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        self.rows.append(
            UsageRow(provider, status, model, endpoint, input_tokens, output_tokens, self.clock())
        )


class DbUsage:
    """Usage tracker backed by the ``api_usage`` table (own short transactions)."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def count_today(self, provider: str) -> int:
        start = datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)
        with self._sf() as s:
            total = s.scalar(
                select(func.coalesce(func.sum(ApiUsage.requests), 0)).where(
                    ApiUsage.provider == provider,
                    ApiUsage.created_at >= start,
                    ApiUsage.status.not_in(NOT_COUNTED_STATUSES),
                )
            )
        return int(total or 0)

    def record(
        self,
        provider: str,
        *,
        status: str,
        model: str | None = None,
        endpoint: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
    ) -> None:
        with self._sf() as s:
            s.add(
                ApiUsage(
                    provider=provider,
                    model=model,
                    endpoint=endpoint,
                    status=status,
                    requests=1,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                )
            )
            s.commit()


class DailyQuota:
    """Hard per-day request ceiling for one provider. ``limit=None`` means unmetered (local)."""

    def __init__(self, provider: str, limit: int | None, usage: UsageTracker) -> None:
        self.provider = provider
        self.limit = limit
        self.usage = usage

    def remaining(self) -> int | None:
        if self.limit is None:
            return None
        return max(0, self.limit - self.usage.count_today(self.provider))

    def exhausted(self) -> bool:
        remaining = self.remaining()
        return remaining is not None and remaining <= 0
