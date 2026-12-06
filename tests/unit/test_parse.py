from pathlib import Path

import pytest

from radar.parse.candidates import score_page, select_candidate_pages
from radar.parse.pdf import (
    OcrUnavailableError,
    cache_is_current,
    detect_printed_page,
    extract_pages,
    load_cache,
    looks_tabular,
    page_texts,
    write_cache,
)


def test_extract_pages_with_fake_ocr(fixture_pdf: Path) -> None:
    calls: list[int] = []

    def fake_ocr(page: object) -> str:
        calls.append(1)
        return "OCR TEXT: ISO 14001 certified plant"

    pages = extract_pages(fixture_pdf, ocr=fake_ocr)
    assert [p.number for p in pages] == [1, 2, 3, 4, 5]
    assert calls == [1]  # only the image-only page is OCR'd
    assert pages[3].ocr and "ISO 14001" in pages[3].text
    assert not pages[0].ocr
    assert "1,47,600 GJ" in pages[2].text
    assert pages[1].printed_page == "2"


def test_extract_pages_ocr_unavailable(fixture_pdf: Path) -> None:
    def no_ocr(page: object) -> str:
        raise OcrUnavailableError("tesseract missing")

    pages = extract_pages(fixture_pdf, ocr=no_ocr)
    assert pages[3].ocr_failed and pages[3].text.strip() == ""


def test_cache_roundtrip(fixture_pdf: Path, tmp_path: Path) -> None:
    pages = extract_pages(fixture_pdf, ocr=None)
    pages[2].tables_text = "[table 1]\nA | B"
    write_cache(tmp_path, 7, "abc", pages)
    assert cache_is_current(tmp_path, 7, "abc")
    assert not cache_is_current(tmp_path, 7, "other")
    assert not cache_is_current(tmp_path, 8, "abc")
    loaded = load_cache(tmp_path, 7)
    assert loaded[3].text == pages[2].text
    assert loaded[3].tables_text == "[table 1]\nA | B"
    assert "A | B" in page_texts(loaded)[3]
    # Re-writing without tables removes a stale tables file.
    pages[2].tables_text = None
    write_cache(tmp_path, 7, "abc", pages)
    assert load_cache(tmp_path, 7)[3].tables_text is None
    assert load_cache(tmp_path, 99) == {}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Header\nbody\n12", "12"),
        ("Page 47\nbody", "47"),
        ("body only text here", None),
        ("x\n47 | Annual Report 2024-25", "47"),
    ],
)
def test_detect_printed_page(text: str, expected: str | None) -> None:
    assert detect_printed_page(text) == expected


def test_looks_tabular() -> None:
    assert looks_tabular("\n".join(f"row {i} 1,000 2,000" for i in range(5)))
    assert not looks_tabular("prose only\nno numbers here")


def test_score_page_word_boundaries() -> None:
    kw = {"gj": 1, "iso 14001": 6}
    assert score_page("Energy 100 GJ and ISO 14001", kw) == 7
    assert score_page("GJX and ISO 140012", kw) == 0


def test_select_candidate_pages_top_k_and_context() -> None:
    pages = {
        1: "cover",
        2: "nothing",
        3: "total energy consumption 100 GJ renewable sources",
        4: "nothing",
        5: "nothing",
        6: "energy consumption",
        7: "nothing",
        8: "nothing",
        9: "nothing",
        10: "scope 1 emissions tco2e",
    }
    assert select_candidate_pages(pages, "energy", top_k=1) == [2, 3, 4]
    assert select_candidate_pages(pages, "energy", top_k=2, context=0) == [3, 10]
    assert select_candidate_pages(pages, "energy", top_k=1, context=1) == [2, 3, 4]
    assert select_candidate_pages({1: "x", 2: "y"}, "energy") == []
    # context does not invent pages outside the document
    assert select_candidate_pages({1: "water withdrawal"}, "environment") == [1]
