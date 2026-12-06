"""Priority = Fit gated by Timing (CLAUDE.md 9.4). Pure."""

from __future__ import annotations

from radar.scoring import config as C


def is_high_fit(tier: str, fit_score: int) -> bool:
    """Tier A, or tier B at/above HIGH_FIT_TIER_B_MIN_SCORE."""
    return tier == "A" or (tier == "B" and fit_score >= C.HIGH_FIT_TIER_B_MIN_SCORE)


def is_live(timing_score: int) -> bool:
    return timing_score >= C.LIVE_SIGNAL_MIN_TIMING


def priority_for(tier: str, fit_score: int, timing_score: int) -> str:
    """'act_now' (high fit + live signal), 'nurture' (high fit, no live signal) or 'ignore'."""
    if not is_high_fit(tier, fit_score):
        return "ignore"
    return "act_now" if is_live(timing_score) else "nurture"
