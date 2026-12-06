"""Regressions found by the first real Gemini run on the synthetic filings (2026-12-07)."""

from decimal import Decimal as D

from helpers import ev, evmap
from radar.briefs.context import map_pain_points
from radar.eval.compare import CompareContext, Label, compare_field
from radar.extract.validation import quote_on_page
from radar.parse.pdf import looks_tabular
from radar.scoring.fit import _fmt_number, compute_fit

PYMUPDF_TABLE = (
    "Parameter (in GJ)\nFY 2024-25 (Current)\nFY 2023-24 (Previous)\n"
    "Total energy consumed from renewable sources (A+B+C)\n20,520\n15,100\n"
    "Total energy consumption (A+B+C+D+E+F)\n2,05,200\n1,88,400\nEnergy intensity\n-\nNil\n"
)


def test_quote_joining_table_cells_with_pipes_matches_one_cell_per_line_text() -> None:
    quote = "Total energy consumption (A+B+C+D+E+F) | 2,05,200 | 1,88,400"
    assert quote_on_page(quote, PYMUPDF_TABLE)
    # Separators are not a wildcard: every cell must still match, in order.
    assert not quote_on_page(
        "Total energy consumption (A+B+C+D+E+F) | 1,88,400 | 2,05,200", PYMUPDF_TABLE
    )
    assert not quote_on_page("Total energy consumption (A+B+C+D+E+F) | 2,05,201", PYMUPDF_TABLE)


def test_one_cell_per_line_tables_are_detected() -> None:
    assert looks_tabular(PYMUPDF_TABLE)
    assert not looks_tabular("Prose page\nwith 2 numbers 2024\nand nothing tabular")


def test_zero_share_is_written_as_0_percent() -> None:
    assert _fmt_number(D(0)) == "0"
    m = evmap(
        ev("total_energy_consumption", value="3,10,500", numeric=310500, unit="GJ", page=4),
        ev("renewable_energy_consumption", value="Nil", numeric=0, unit="GJ", page=4),
    )
    assert "0% renewable (p.4)" in compute_fit(m).reason


def test_scanned_page_misses_are_ocr_not_wrong_page() -> None:
    label = Label(
        field_name="water_withdrawal", status="found", value="2,10,000", unit="kL", page=5
    )
    c = compare_field(label, None, CompareContext(pages_sent=[], ocr_pages={1, 2, 3, 4, 5, 6}))
    assert c.miss_reason == "ocr"
    c2 = compare_field(label, None, CompareContext(pages_sent=[1, 2], ocr_pages=set()))
    assert c2.miss_reason == "wrong_page"


def test_not_assessed_is_not_an_assurance_pain_point() -> None:
    negative = evmap(
        ev("assurance_status", value="The BRSR has not been independently assessed for this year.")
    )
    assert map_pain_points(negative) == []
    positive = evmap(ev("assurance_status", value="Reasonable assurance by Example LLP"))
    assert [p.need for p in map_pain_points(positive)] == ["audit_trail"]
