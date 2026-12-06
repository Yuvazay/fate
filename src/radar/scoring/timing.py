"""Timing score (CLAUDE.md 9.3). Pure: signals and ``now`` in, score out.

per-signal = base(type) × clamp(confidence, 0, 1) × 0.5 ** (age_days / half_life),
and 0 once older than MAX_SIGNAL_AGE_DAYS. Account timing = max per-signal score plus a
capped bonus for each additional distinct live signal type. Recomputed on every read, so
stale signals fade without rewriting rows. Age is measured from ``published_at`` when known,
else ``detected_at``; a future timestamp counts as age 0.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from radar.evidence import SignalRecord
from radar.scoring import config as C


def decay(
    age_days: float,
    half_life_days: float = C.DEFAULT_HALF_LIFE_DAYS,
    max_age_days: float = C.MAX_SIGNAL_AGE_DAYS,
) -> float:
    """Freshness multiplier in [0, 1]."""
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    age = max(0.0, age_days)
    if age > max_age_days:
        return 0.0
    return float(0.5 ** (age / half_life_days))


def clamp01(value: Decimal | float | None) -> float:
    if value is None:
        return 0.0
    return min(1.0, max(0.0, float(value)))


def signal_age_days(sig: SignalRecord, now: datetime) -> float:
    ref = sig.published_at or sig.detected_at
    return (now - ref).total_seconds() / 86400.0


def signal_timing(sig: SignalRecord, now: datetime) -> int:
    """Timing score 0..100 for one signal. Unknown types score 0."""
    base = C.SIGNAL_BASE_SCORES.get(sig.signal_type, 0)
    if base == 0:
        return 0
    half_life = C.HALF_LIFE_DAYS.get(sig.signal_type, C.DEFAULT_HALF_LIFE_DAYS)
    raw = base * clamp01(sig.llm_confidence) * decay(signal_age_days(sig, now), half_life)
    return int(Decimal(str(raw)).quantize(Decimal(1), ROUND_HALF_UP))


@dataclass
class TimingResult:
    score: int
    top_signal_id: int | None
    per_signal: dict[int | None, int] = field(default_factory=dict)
    live_types: list[str] = field(default_factory=list)
    timing_version: str = C.TIMING_VERSION


def account_timing(signals: list[SignalRecord], now: datetime) -> TimingResult:
    """Combine an account's signals: max + capped bonus for corroborating distinct types."""
    scored = [(signal_timing(s, now), s) for s in signals]
    live = [(sc, s) for sc, s in scored if sc > 0]
    if not live:
        return TimingResult(0, None, {s.id: sc for sc, s in scored})
    top_score, top = max(live, key=lambda x: (x[0], x[1].id or 0))
    distinct = sorted({s.signal_type for _, s in live})
    bonus = min(C.CORROBORATION_BONUS_CAP, C.CORROBORATION_BONUS_PER_TYPE * (len(distinct) - 1))
    return TimingResult(
        score=min(100, top_score + bonus),
        top_signal_id=top.id,
        per_signal={s.id: sc for sc, s in scored},
        live_types=distinct,
    )
