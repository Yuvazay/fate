"""Builds a small synthetic BRSR-like PDF for tests.

The company and every number in it are fictional ("Fixture Realty Ltd"); it exists only so
parsing, extraction (with a mocked LLM), validation and scoring can be tested end to end.
Page 4 is left without a text layer (an image-only page) to exercise the OCR path.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

PAGES: list[str] = [
    # page 1
    "Business Responsibility and Sustainability Report\nFixture Realty Ltd\nFY 2024-25\n1",
    # page 2
    "SECTION A: GENERAL DISCLOSURES\n"
    "Details of business activities\n"
    "Description of main activity: Real estate development and leasing of commercial "
    "office parks.\n"
    "Markets served: 6 states in India\n"
    "Number of locations where plants and/or operations/offices of the entity are situated\n"
    "Location | Number of plants | Number of offices | Total\n"
    "National | 0 | 62 | 62\n"
    "International | Nil | Nil | Nil\n2",
    # page 3
    "PRINCIPLE 6\n"
    "Total energy consumption (A+B+C+D+E+F) 1,47,600 GJ (FY 2024-25) 1,20,000 GJ (FY 2023-24)\n"
    "Total energy consumed from renewable sources 14,760 GJ\n"
    "Energy intensity per square foot of leased area 0.021 GJ/sq ft\n"
    "Total Scope 1 emissions 2,150 tCO2e\n"
    "Total Scope 2 emissions 29,400 tCO2e\n"
    "Total volume of water withdrawal (in kilolitres) 3,85,000 kL\n"
    "Total waste generated 1,240 metric tonnes\n3",
    # page 4: image-only page (no text layer) — filled in by the builder below
    "",
    # page 5
    "Certifications and targets\n"
    "Two office parks hold IGBC Platinum green building certification.\n"
    "The Company targets net zero operational emissions by 2040.\n"
    "Independent assessment: reasonable assurance of BRSR Core by Example Assurance LLP.\n5",
]


def build(path: Path) -> Path:
    doc = pymupdf.open()
    for text in PAGES:
        page = doc.new_page(width=595, height=842)
        if text:
            page.insert_text((40, 60), text, fontsize=9)
        else:
            # A drawn rectangle only: no extractable text, so the parser must try OCR.
            page.draw_rect(pymupdf.Rect(40, 40, 300, 200), color=(0, 0, 0))
    doc.save(path)
    doc.close()
    return path


if __name__ == "__main__":  # pragma: no cover
    out = build(Path(__file__).with_name("fixture_brsr.pdf"))
    print(out)
