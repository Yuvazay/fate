"""Fit scoring: band boundaries, missing inputs, unvalidated weighting, golden accounts."""

from decimal import Decimal as D

import pytest

from helpers import ev, evmap
from radar.scoring import config as C
from radar.scoring.fit import (
    cert_gap_factor,
    completeness_factor,
    compute_fit,
    energy_factor,
    facility_factor,
    geography_factor,
    normalize_sector,
    renewable_gap_factor,
    resolve_facilities,
    sector_factor,
    targets_factor,
    tier_for,
)


def fixture_realty() -> dict:
    """Golden account A: the synthetic Fixture Realty filing, fully validated."""
    return evmap(
        ev(
            "sector",
            value="Real estate development and leasing of commercial office parks",
            page=2,
            id=1,
        ),
        ev("states_countries_of_operation", value="6 states in India", page=2, id=2),
        ev("facility_count_total", status="not_found"),
        ev("facility_count_national", value="62", numeric=62, page=2, id=3),
        ev("facility_count_international", value="Nil", numeric=0, page=2, id=4),
        ev("total_energy_consumption", value="1,47,600", numeric=147600, unit="GJ", page=3, id=5),
        ev("renewable_energy_consumption", value="14,760", numeric=14760, unit="GJ", page=3, id=6),
        ev("scope1_emissions", value="2,150", numeric=2150, unit="tCO2e", page=3, id=7),
        ev("scope2_emissions", value="29,400", numeric=29400, unit="tCO2e", page=3, id=8),
        ev("water_withdrawal", value="3,85,000", numeric=385000, unit="kL", page=3, id=9),
        ev("waste_generated", value="1,240", numeric=1240, unit="t", page=3, id=10),
        ev("iso_14001", status="not_found"),
        ev("iso_50001", status="not_found"),
        ev("green_building_certification", value="IGBC Platinum", page=5, id=11),
        ev("sustainability_targets", value="net zero operational emissions by 2040", page=5, id=12),
    )


# ------------------------------------------------------------------ golden ---------------


def test_golden_account_a_score_tier_reason() -> None:
    r = compute_fit(fixture_realty())
    points = {f.factor: f.points for f in r.factors}
    assert points == {
        "sector": D(15),
        "facility_count": D(20),
        "energy_consumption": D(10),
        "certification_gap": D(10),
        "renewable_gap": D(3),
        "sustainability_targets": D(5),
        "geography": D(5),
        "data_completeness": D("13.5"),
    }
    assert r.score == 82 and r.tier == "A"
    assert r.reason == (
        "Score 82: Real estate (p.2), 62 facilities (p.2), 41 GWh energy (p.3), "
        "no ISO 14001 found, 10% renewable (p.3), dated targets (p.5)."
    )
    assert r.scoring_version == C.SCORING_VERSION


def test_golden_account_b_thin_unvalidated_evidence() -> None:
    m = evmap(
        ev(
            "total_energy_consumption",
            value="50,00,000",
            numeric=5000000,
            unit="GJ",
            page=47,
            validated=False,
            id=9,
        )
    )
    r = compute_fit(m)
    assert r.score == 11 and r.tier == "C"
    assert r.reason == (
        "Score 11: 1,389 GWh energy (p.47) [unvalidated]; sector not found, facility count "
        "not found, ISO 14001 status unclear, renewable share not found, sustainability "
        "targets not found."
    )


def test_golden_account_c_nothing_found() -> None:
    m = evmap(ev("sector", status="not_disclosed"), ev("iso_14001", status="not_disclosed"))
    r = compute_fit(m)
    assert r.score == 0 and r.tier == "C"
    assert r.reason == (
        "Score 0: no ISO 14001 found; sector not disclosed, facility count not found, energy "
        "consumption not found, renewable share not found, sustainability targets not found."
    )


def test_empty_evidence_still_computes() -> None:
    r = compute_fit({})
    assert r.score == 0 and r.tier == "C"
    assert r.reason.startswith("Score 0: no evidence found; sector not found")


def test_breakdown_json_is_complete_and_serializable() -> None:
    import json

    r = compute_fit(fixture_realty())
    b = r.breakdown_json()
    json.dumps(b)
    assert [f["factor"] for f in b["factors"]] == [
        "sector",
        "facility_count",
        "energy_consumption",
        "certification_gap",
        "renewable_gap",
        "sustainability_targets",
        "geography",
        "data_completeness",
    ]
    assert sum(f["max_points"] for f in b["factors"]) == 100
    assert b["factors"][1]["evidence_ids"] == [3, 4]
    assert b["factors"][1]["inputs"]["method"] == "national + international"


def test_reason_contains_no_number_without_evidence() -> None:
    """Every number in the golden reason is the score, an evidence value, a derived value or a
    page that holds evidence."""
    import re

    r = compute_fit(fixture_realty())
    allowed = {"82", "2", "62", "41", "3", "14001", "10", "5"}
    assert set(re.findall(r"\d+", r.reason)) <= allowed


# ------------------------------------------------------------------ boundaries -----------


@pytest.mark.parametrize(
    ("count", "points"),
    [(0, 0), (1, 5), (5, 5), (6, 10), (20, 10), (21, 15), (50, 15), (51, 20), (5000, 20)],
)
def test_facility_bands(count: int, points: int) -> None:
    f = facility_factor(evmap(ev("facility_count_total", value=str(count), numeric=count)))
    assert f.points == D(points)


@pytest.mark.parametrize(
    ("gj", "points"),
    [
        ("0", 0),
        ("0.5", 5),
        ("35999.99", 5),
        ("36000", 10),
        ("179999", 10),
        ("180000", 15),
        ("719999", 15),
        ("720000", 20),
        ("90000000", 20),
    ],
)
def test_energy_bands(gj: str, points: int) -> None:
    f = energy_factor(evmap(ev("total_energy_consumption", value=gj, numeric=gj, unit="GJ")))
    assert f.points == D(points)


@pytest.mark.parametrize(
    ("share", "points"),
    [
        ("0", 5),
        ("9.99", 5),
        ("10", 3),
        ("29.99", 3),
        ("30", 1),
        ("59.99", 1),
        ("60", 0),
        ("100", 0),
    ],
)
def test_renewable_gap_bands(share: str, points: int) -> None:
    m = evmap(
        ev("total_energy_consumption", value="100", numeric=100, unit="GJ"),
        ev("renewable_energy_consumption", value=share, numeric=share, unit="GJ"),
    )
    assert renewable_gap_factor(m).points == D(points)


@pytest.mark.parametrize(
    ("score", "tier"), [(0, "C"), (49, "C"), (50, "B"), (74, "B"), (75, "A"), (100, "A")]
)
def test_tier_boundaries(score: int, tier: str) -> None:
    assert tier_for(score) == tier


# ------------------------------------------------------------------ factor rules ---------


def test_unvalidated_fields_count_half_and_are_flagged() -> None:
    m = evmap(ev("facility_count_total", value="60", numeric=60, validated=False, page=4))
    f = facility_factor(m)
    assert f.points == D(10) and f.inputs["validated"] is False
    assert "60 facilities (p.4) [unvalidated]" in compute_fit(m).reason


def test_missing_is_never_zero_value() -> None:
    """A missing renewable value is 'not found', not a 0% share (which would score 5)."""
    m = evmap(
        ev("total_energy_consumption", value="100", numeric=100, unit="GJ"),
        ev("renewable_energy_consumption", status="not_disclosed"),
    )
    f = renewable_gap_factor(m)
    assert f.points == 0 and f.note == "renewable share not disclosed"


def test_energy_found_but_unit_unclear_scores_zero() -> None:
    m = evmap(ev("total_energy_consumption", value="100", numeric=None))
    f = energy_factor(m)
    assert f.points == 0 and "unit unclear" in f.note


def test_facility_resolution_order() -> None:
    base = [
        ev("facility_count_plants", value="3", numeric=3),
        ev("facility_count_offices", value="4", numeric=4),
    ]
    assert resolve_facilities(evmap(*base))[0] == 7
    with_nat = [
        *base,
        ev("facility_count_national", value="10", numeric=10),
        ev("facility_count_international", value="2", numeric=2),
    ]
    assert resolve_facilities(evmap(*with_nat))[0] == 12
    with_total = [*with_nat, ev("facility_count_total", value="15", numeric=15)]
    assert resolve_facilities(evmap(*with_total))[0] == 15
    only_national = evmap(ev("facility_count_national", value="10", numeric=10))
    assert resolve_facilities(only_national)[0] is None  # never assume international = 0


def test_cert_gap_rules() -> None:
    fac = facility_factor(evmap(ev("facility_count_total", value="60", numeric=60)))
    none_found = evmap(*(ev(n, status="not_found") for n in C.CERT_FIELDS))
    assert cert_gap_factor(none_found, fac).points == D(15)
    all_certified = evmap(
        ev("iso_14001", value="Yes"),
        ev("iso_50001", value="Yes"),
        ev("green_building_certification", value="LEED Gold"),
    )
    assert cert_gap_factor(all_certified, fac).points == 0
    explicit_no = evmap(
        ev("iso_14001", value="No"),
        ev("iso_50001", value="No"),
        ev("green_building_certification", status="not_disclosed"),
    )
    assert cert_gap_factor(explicit_no, fac).points == D(15)
    unknown = evmap(ev("iso_14001", status="ambiguous", value="?"))
    assert cert_gap_factor(unknown, fac).points == 0  # missing rows and ambiguity → 0
    unvalidated_yes = evmap(
        ev("iso_14001", value="Yes", validated=False),
        ev("iso_50001", value="Yes"),
        ev("green_building_certification", value="IGBC"),
    )
    assert cert_gap_factor(unvalidated_yes, fac).points == D(15) * D("0.5") / 3
    unparseable = evmap(ev("iso_14001", value="in progress"))
    assert cert_gap_factor(unparseable, fac).points == 0
    no_facilities = facility_factor({})
    assert cert_gap_factor(none_found, no_facilities).points == 0
    assert cert_gap_factor(none_found, no_facilities).note == "needs a facility count"


def test_sector_rules() -> None:
    assert normalize_sector("Software services and consulting") == "it_ites"
    assert normalize_sector("Multi-specialty hospital chain") == "healthcare"
    assert normalize_sector("Manufacture of cement") == "manufacturing"
    assert normalize_sector("Real Estate Investment Trust") == "real_estate"
    assert normalize_sector("Shipping and logistics") == "other"
    assert normalize_sector(None) is None
    f = sector_factor(evmap(ev("sector", value="Shipping and logistics")), None)
    assert f.points == 0 and "not a target sector" in f.note
    uni = sector_factor({}, "Banking")
    assert uni.points == D("7.5") and uni.inputs["source"] == "universe list"
    r = compute_fit({}, universe_sector="Banking")
    assert "BFSI (universe list)" in r.reason


def test_targets_geography_completeness() -> None:
    dated = targets_factor(evmap(ev("sustainability_targets", value="Net zero by 2045")))
    undated = targets_factor(
        evmap(
            ev(
                "sustainability_targets",
                value="Reduce emissions",
                quote="We aim to reduce emissions",
            )
        )
    )
    assert dated.points == 5 and undated.points == 2
    assert (
        geography_factor(
            evmap(ev("states_countries_of_operation", value="Maharashtra and Karnataka"))
        ).points
        == 5
    )
    assert (
        geography_factor(
            evmap(ev("states_countries_of_operation", value="International only: USA, UK"))
        ).points
        == 0
    )
    assert geography_factor({}).points == 0
    comp = completeness_factor(
        evmap(
            ev("sector", value="x"), ev("water_withdrawal", value="1", numeric=1, validated=False)
        )
    )
    assert comp.points == D(15) * D("1.5") / 10
    assert comp.inputs["fields"]["water_withdrawal"] == "unvalidated"
    assert comp.inputs["fields"]["scope1_emissions"] == "missing"


def test_score_is_clamped_and_integer() -> None:
    r = compute_fit(fixture_realty())
    assert isinstance(r.score, int) and 0 <= r.score <= 100


def test_weights_sum_to_100() -> None:
    total = (
        C.MAX_SECTOR
        + C.MAX_FACILITY
        + C.MAX_ENERGY
        + C.MAX_CERT_GAP
        + C.MAX_RENEWABLE_GAP
        + C.MAX_TARGETS
        + C.MAX_GEOGRAPHY
        + C.MAX_COMPLETENESS
    )
    assert total == 100


@pytest.mark.parametrize(
    ("value", "fragment"),
    [
        ("Yes", "ISO 14001 certified (p.1)"),
        ("No", "not ISO 14001 certified (p.1)"),
        ("planned", "ISO 14001 status unclear"),
    ],
)
def test_reason_iso_14001_variants(value: str, fragment: str) -> None:
    assert fragment in compute_fit(evmap(ev("iso_14001", value=value))).reason


def test_reason_small_numbers_use_decimals() -> None:
    m = evmap(
        ev("total_energy_consumption", value="1,800", numeric=1800, unit="GJ", page=2),
        ev("renewable_energy_consumption", value="90", numeric=90, unit="GJ", page=2),
    )
    reason = compute_fit(m).reason
    assert "0.50 GWh energy (p.2)" in reason and "5.0% renewable (p.2)" in reason
