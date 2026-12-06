from decimal import Decimal as D

from helpers import ev, evmap
from radar.extract.validation import (
    cross_field_checks,
    normalize_for_match,
    quote_on_page,
    validate_all,
    validate_field,
    value_in_quote,
)

PAGE = (
    "Total energy consumption (A+B+C)   1,47,600 GJ\nTotal energy consumed from\n"
    "renewable sources 14,760 GJ"
)


def test_quote_on_page_whitespace_case_and_ligatures() -> None:
    assert quote_on_page("total energy consumption (A+B+C) 1,47,600 GJ", PAGE)
    assert quote_on_page("consumed from renewable sources", PAGE)  # spans a line break
    assert quote_on_page("certiﬁed", "Certified under ISO")  # ﬁ ligature
    assert quote_on_page("2023–24", "FY 2023-24")  # en dash vs hyphen
    assert not quote_on_page("1,47,601 GJ", PAGE)
    assert not quote_on_page("", PAGE)


def test_normalize_for_match_soft_hyphen() -> None:
    assert normalize_for_match("re­newable") == "renewable"


def test_value_in_quote() -> None:
    assert value_in_quote("1,47,600", "consumption 1,47,600 GJ")
    assert value_in_quote("147600", "consumption 1,47,600 GJ")  # grouping differs
    assert not value_in_quote("1,20,000", "consumption 1,47,600 GJ")
    assert value_in_quote("Nil", "International Nil Nil")
    assert not value_in_quote("Nil", "International 10 20")
    assert not value_in_quote("Nil", "value 105")  # a stray '0' digit is not 'zero'


def test_validate_found_ok() -> None:
    e = ev(
        "total_energy_consumption",
        value="1,47,600",
        numeric=147600,
        unit="GJ",
        page=1,
        quote="Total energy consumption (A+B+C) 1,47,600 GJ",
    )
    out = validate_field(e, {1: PAGE})
    assert out.validated, out.notes


def test_validate_quote_not_on_page() -> None:
    e = ev(
        "total_energy_consumption",
        value="1,47,600",
        numeric=147600,
        unit="GJ",
        page=2,
        quote="Total energy consumption (A+B+C) 1,47,600 GJ",
    )
    out = validate_field(e, {1: PAGE, 2: "other page"})
    assert not out.validated and "quote not found on page" in out.notes


def test_validate_page_missing_from_cache_and_missing_quote() -> None:
    e = ev("total_energy_consumption", value="1", numeric=1, unit="GJ", page=9, quote="x 1")
    assert "page 9 not in text cache" in validate_field(e, {1: PAGE}).notes
    e2 = ev("water_withdrawal", value="5", numeric=5, unit="kL", page=1, quote="")
    notes = validate_field(e2, {1: PAGE}).notes
    assert "missing quote" in notes


def test_validate_number_not_in_quote() -> None:
    e = ev(
        "total_energy_consumption",
        value="99",
        numeric=99,
        unit="GJ",
        page=1,
        quote="Total energy consumption (A+B+C) 1,47,600 GJ",
    )
    assert "numeric value not in quote" in validate_field(e, {1: PAGE}).notes


def test_validate_unit_unclear_and_count_rules() -> None:
    e = ev(
        "total_energy_consumption",
        value="1,47,600",
        numeric=None,
        page=1,
        quote="Total energy consumption (A+B+C) 1,47,600 GJ",
    )
    assert any("unit_unclear" in n for n in validate_field(e, {1: PAGE}).notes)
    c = ev("facility_count_total", value="6.5", numeric=None, page=1, quote="total 6.5")
    assert "not a non-negative integer count" in validate_field(c, {1: "total 6.5"}).notes
    big = ev(
        "facility_count_total", value="2000000", numeric=2000000, page=1, quote="total 2000000"
    )
    assert "facility count out of range" in validate_field(big, {1: "total 2000000"}).notes


def test_validate_long_quote_and_text_field() -> None:
    long_quote = "a" * 301
    e = ev("sector", value="Real estate", page=1, quote=long_quote)
    assert "quote longer than 300 chars" in validate_field(e, {1: long_quote}).notes
    t = ev("sector", value="Real estate", page=1, quote="Real estate development")
    assert validate_field(t, {1: "Main activity: Real estate development"}).validated
    empty = ev("sector", value="", page=1, quote="Real estate development")
    assert "missing value" in validate_field(empty, {1: "Real estate development"}).notes


def test_validate_not_found_is_not_validated() -> None:
    e = ev("iso_14001", status="not_found")
    out = validate_field(e, {})
    assert not out.validated and out.notes == ["no value to validate (status=not_found)"]


def test_validate_unknown_field() -> None:
    e = ev("made_up_field", value="1", page=1, quote="1")
    assert "unknown field made_up_field" in validate_field(e, {1: "1"}).notes


def test_cross_field_checks() -> None:
    m = evmap(
        ev("total_energy_consumption", numeric=100, value="100"),
        ev("renewable_energy_consumption", numeric=150, value="150"),
        ev("facility_count_total", numeric=10, value="10"),
        ev("facility_count_plants", numeric=3, value="3"),
        ev("facility_count_offices", numeric=4, value="4"),
        ev("facility_count_national", numeric=9, value="9"),
        ev("facility_count_international", numeric=0, value="0"),
    )
    failures = cross_field_checks(m)
    assert failures["renewable_energy_consumption"] == ["renewable energy exceeds total energy"]
    assert len(failures["facility_count_total"]) == 2


def test_cross_field_consistent() -> None:
    m = evmap(
        ev("facility_count_total", numeric=62, value="62"),
        ev("facility_count_national", numeric=62, value="62"),
        ev("facility_count_international", numeric=0, value="Nil"),
        ev("total_energy_consumption", numeric=D(100), value="100"),
        ev("renewable_energy_consumption", numeric=D(100), value="100"),
    )
    assert cross_field_checks(m) == {}


def test_validate_all_applies_cross_failures() -> None:
    page = "Total energy 100 GJ. Renewable 150 GJ"
    m = evmap(
        ev(
            "total_energy_consumption",
            value="100",
            numeric=100,
            unit="GJ",
            page=1,
            quote="Total energy 100 GJ",
        ),
        ev(
            "renewable_energy_consumption",
            value="150",
            numeric=150,
            unit="GJ",
            page=1,
            quote="Renewable 150 GJ",
        ),
    )
    out = validate_all(m, {1: page})
    assert out["total_energy_consumption"].validated
    assert not out["renewable_energy_consumption"].validated
    assert "renewable energy exceeds total" in (
        out["renewable_energy_consumption"].validation_notes or ""
    )
