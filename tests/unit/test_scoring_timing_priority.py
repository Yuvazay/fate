import pytest

from helpers import NOW, signal
from radar.scoring import config as C
from radar.scoring.priority import is_high_fit, is_live, priority_for
from radar.scoring.timing import account_timing, clamp01, decay, signal_timing


def test_decay_half_life_and_floor() -> None:
    assert decay(0) == 1.0
    assert decay(21) == pytest.approx(0.5)
    assert decay(42) == pytest.approx(0.25)
    assert decay(90) == pytest.approx(0.5 ** (90 / 21))
    assert decay(90.01) == 0.0
    assert decay(-5) == 1.0  # future timestamps count as fresh
    with pytest.raises(ValueError):
        decay(1, half_life_days=0)


def test_clamp01() -> None:
    assert clamp01(None) == 0.0
    assert clamp01(1.7) == 1.0
    assert clamp01(-0.2) == 0.0


@pytest.mark.parametrize(
    ("stype", "days", "conf", "expected"),
    [
        ("esg_report_released", 0, 1.0, 80),
        ("esg_report_released", 21, 1.0, 40),
        ("esg_report_released", 0, 0.5, 40),
        ("facility_expansion", 0, 1.0, 90),
        ("hiring_cluster", 0, 1.0, 70),
        ("certification_news", 0, 1.0, 60),
        ("generic_mention", 0, 1.0, 20),
        ("irrelevant", 0, 1.0, 0),
        ("made_up_type", 0, 1.0, 0),
        ("esg_report_released", 0, 1.5, 80),
        ("esg_report_released", 0, None, 0),
        ("esg_report_released", 91, 1.0, 0),
    ],
)
def test_signal_timing(stype: str, days: float, conf: float | None, expected: int) -> None:
    assert signal_timing(signal(stype, days_old=days, confidence=conf), NOW) == expected


def test_signal_age_falls_back_to_detected_at() -> None:
    s = signal("esg_report_released", days_old=21)
    s2 = type(s)(
        id=1,
        signal_type=s.signal_type,
        llm_confidence=1.0,
        published_at=None,
        detected_at=s.detected_at,
    )
    assert signal_timing(s2, NOW) == 40


def test_account_timing_max_plus_capped_bonus() -> None:
    assert account_timing([], NOW).score == 0
    one = account_timing([signal("esg_report_released", id=1)], NOW)
    assert one.score == 80 and one.top_signal_id == 1
    two = account_timing(
        [signal("esg_report_released", id=1), signal("facility_expansion", id=2)], NOW
    )
    assert two.score == 95 and two.top_signal_id == 2
    same_type = account_timing(
        [signal("esg_report_released", id=1), signal("esg_report_released", id=2, days_old=1)], NOW
    )
    assert same_type.score == 80  # no bonus for repeats of one type
    many = account_timing(
        [
            signal(t, id=i)
            for i, t in enumerate(
                [
                    "facility_expansion",
                    "esg_report_released",
                    "certification_news",
                    "hiring_cluster",
                ]
            )
        ],
        NOW,
    )
    assert many.score == 100  # 90 + capped 10
    with_irrelevant = account_timing(
        [signal("irrelevant", id=1), signal("generic_mention", id=2)], NOW
    )
    assert with_irrelevant.score == 20 and with_irrelevant.live_types == ["generic_mention"]
    stale = account_timing([signal("facility_expansion", days_old=120)], NOW)
    assert stale.score == 0 and stale.top_signal_id is None


@pytest.mark.parametrize(
    ("tier", "score", "high"),
    [("A", 75, True), ("B", 74, True), ("B", 65, True), ("B", 64, False), ("C", 49, False)],
)
def test_high_fit(tier: str, score: int, high: bool) -> None:
    assert is_high_fit(tier, score) is high


@pytest.mark.parametrize(
    ("tier", "score", "timing", "expected"),
    [
        ("A", 80, 50, "act_now"),
        ("A", 80, 49, "nurture"),
        ("B", 65, 100, "act_now"),
        ("B", 64, 100, "ignore"),
        ("C", 40, 100, "ignore"),
        ("C", 40, 0, "ignore"),
        ("A", 99, 0, "nurture"),
    ],
)
def test_priority_matrix(tier: str, score: int, timing: int, expected: str) -> None:
    assert priority_for(tier, score, timing) == expected


def test_thresholds_are_the_documented_defaults() -> None:
    assert C.LIVE_SIGNAL_MIN_TIMING == 50 and is_live(50) and not is_live(49)
    assert C.DEFAULT_HALF_LIFE_DAYS == 21 and C.MAX_SIGNAL_AGE_DAYS == 90
