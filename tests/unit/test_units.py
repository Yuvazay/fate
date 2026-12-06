from decimal import Decimal as D

import pytest

from radar.extract.units import (
    extract_numbers,
    gj_to_gwh,
    normalize,
    parse_number,
    renewable_share_pct,
    unit_factor,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1,23,456", D(123456)),
        ("1,234,567.89", D("1234567.89")),
        ("123456", D(123456)),
        ("0.021", D("0.021")),
        ("1.2 lakh", D(120000)),
        ("3 crore", D(30000000)),
        ("2.5 million", D(2500000)),
        ("1.5 Cr", D(15000000)),
        ("Nil", D(0)),
        ("ZERO", D(0)),
        ("12,345 GJ", D(12345)),
        ("approx. 500 GJ", D(500)),
    ],
)
def test_parse_number(text: str, expected: D) -> None:
    assert parse_number(text) == expected


@pytest.mark.parametrize("text", [None, "", "-", "–", "NA", "N.A.", "Not applicable", "n/a"])
def test_parse_number_no_number(text: str | None) -> None:
    assert parse_number(text) is None


def test_extract_numbers_no_negative_from_year_range() -> None:
    assert extract_numbers("FY 2023-24 and 1,23,456") == [D(2023), D(24), D(123456)]


@pytest.mark.parametrize(
    ("unit", "family", "factor"),
    [
        ("GJ", "energy", D(1)),
        ("Giga Joules", "energy", D(1)),
        ("gigajoules", "energy", D(1)),
        ("kWh", "energy", D("0.0036")),
        ("MWh", "energy", D("3.6")),
        ("GWh", "energy", D(3600)),
        ("TJ", "energy", D(1000)),
        ("MJ", "energy", D("0.001")),
        ("tCO2e", "emissions", D(1)),
        ("tCO₂e", "emissions", D(1)),
        ("MT CO2e", "emissions", D(1)),
        ("Metric tonnes of CO2 equivalent", "emissions", D(1)),
        ("ktCO2e", "emissions", D(1000)),
        ("kgCO2e", "emissions", D("0.001")),
        ("kL", "water", D(1)),
        ("KL", "water", D(1)),
        ("m³", "water", D(1)),
        ("cubic metres", "water", D(1)),
        ("ML", "water", D(1000)),
        ("Million litres", "water", D(1000)),
        ("litres", "water", D("0.001")),
        ("lakh kL", "water", D(100000)),
        ("metric tonnes", "waste", D(1)),
        ("MT", "waste", D(1)),
        ("kg", "waste", D("0.001")),
    ],
)
def test_unit_factor(unit: str, family: str, factor: D) -> None:
    assert unit_factor(unit, family) == factor


@pytest.mark.parametrize(
    ("unit", "family"),
    [
        ("Joules or multiples", "energy"),
        ("barrels", "energy"),
        ("", "water"),
        (None, "waste"),
        ("GJ", "count"),
        ("kL", "unknown"),
    ],
)
def test_unit_factor_unrecognized(unit: str | None, family: str) -> None:
    assert unit_factor(unit, family) is None


def test_normalize_energy_mwh_to_gj() -> None:
    n = normalize("41,000", "MWh", "energy")
    assert n.value == D("147600.0") and n.unit == "GJ" and n.note is None


def test_normalize_unit_inside_value() -> None:
    n = normalize("1,47,600 GJ", None, "energy")
    assert n.value == D(147600) and n.unit == "GJ"


def test_normalize_unit_unclear_never_guesses() -> None:
    n = normalize("147600", None, "energy")
    assert n.value is None and n.note == "unit_unclear"
    n2 = normalize("147600", "Joules or multiples", "energy")
    assert n2.value is None and n2.note == "unit_unclear"


def test_normalize_count() -> None:
    assert normalize("62", None, "count").value == D(62)
    assert normalize("Nil", None, "count").value == D(0)
    assert normalize("6.5", None, "count").note == "not_a_count"
    assert normalize("-", None, "count").value is None


def test_normalize_as_disclosed_and_none() -> None:
    n = normalize("0.021", "GJ/sq ft", "as_disclosed")
    assert n.value == D("0.021") and n.unit == "GJ/sq ft"
    assert normalize("anything", "x", "none").value is None


def test_normalize_lakh_multiplier_with_unit() -> None:
    n = normalize("3.85 lakh", "kL", "water")
    assert n.value == D("385000.00")


def test_gwh_and_share() -> None:
    assert gj_to_gwh(D(147600)) == D(41)
    assert renewable_share_pct(D(147600), D(14760)) == D(10)
    assert renewable_share_pct(None, D(1)) is None
    assert renewable_share_pct(D(0), D(0)) is None
