"""Generate SYNTHETIC BRSR-style filings for 10 fictional companies, plus ground-truth labels.

Everything here is invented for testing: company names, identifiers (``SYN...``, not real
ISINs) and every figure. Each PDF says "SYNTHETIC TEST DATA" on every page. Outputs:

- ``data/mock/filings/<id>_FY2024-25.pdf``  (deterministic bytes, so hashes are stable)
- ``data/mock/universe.csv``                 (ingest with ``radar ingest filings --list``)
- ``data/eval/labels/<id>.json``             (labels generated from the same source data)
- ``data/mock/web/<id>/esg.html``            (ESG pages; ``--esg-version 2`` publishes news)

Variety on purpose: different sectors, units (GJ / MWh / kWh), Indian digit grouping,
current-vs-previous-year columns (one filing with the columns reversed), a table split across
two pages, explicit "not certified" statements, a manual-data note, and one filing whose pages
are images only ("scanned"), which needs OCR.

Run:  python scripts/make_mock_data.py [--esg-version 1|2] [--port 8765]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
MOCK = ROOT / "data" / "mock"
LABELS = ROOT / "data" / "eval" / "labels"
FY = "FY2024-25"
FIXED_DATE = "D:20250630120000+05'30'"
WATERMARK = "SYNTHETIC TEST DATA - fictional company, invented figures"


def inr(n: int) -> str:
    """Indian digit grouping: 4823000 -> '48,23,000'."""
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups) + "," + tail


@dataclass
class Company:
    id: str
    name: str
    sector_text: str
    markets: str
    hq_city: str
    hq_state: str
    nat: tuple[int, int]  # (plants, offices)
    intl: tuple[int, int]
    total_row: bool
    intl_nil_word: bool
    energy_unit: str  # as printed in the table header: GJ | MWh | kWh
    total_energy: int
    total_energy_prev: int
    renewable: int | None  # None -> printed as "Nil"
    renewable_prev: int
    intensity: str
    scope1: int
    scope2: int
    water: int
    water_prev: int
    waste: int
    iso_14001: str | None  # "Yes" | "No" | None (not mentioned)
    iso_45001: str | None
    iso_50001: str | None
    green: str | None
    targets: str | None
    assurance: str | None
    data_note: str | None
    scanned: bool = False
    split_energy_table: bool = False
    reversed_years: bool = False
    esg_news: str | None = None  # published on the ESG page in version 2
    pages: dict[str, int] = field(default_factory=dict)


COMPANIES: list[Company] = [
    Company(
        "SYN0000000001",
        "Orchidgrove Realty Ltd",
        "Development and leasing of commercial office parks",
        "6 states in India",
        "Pune",
        "Maharashtra",
        (0, 64),
        (0, 0),
        False,
        True,
        "GJ",
        205200,
        188400,
        20520,
        15100,
        "0.019 GJ per sq ft of leased area",
        1850,
        41200,
        512000,
        498000,
        1310,
        None,
        None,
        None,
        "IGBC Platinum",
        "net zero operational emissions by 2040",
        "Reasonable assurance of BRSR Core by Example Assurance LLP",
        None,
        esg_news="Our Business Responsibility and Sustainability Report for FY 2024-25 is "
        "now published, covering all 64 office parks.",
    ),
    Company(
        "SYN0000000002",
        "Saffronline Software Services Ltd",
        "Information technology and software services",
        "18 states in India and 6 countries",
        "Bengaluru",
        "Karnataka",
        (0, 18),
        (0, 6),
        True,
        False,
        "MWh",
        52000,
        49500,
        31200,
        27100,
        "0.31 MWh per employee",
        920,
        23800,
        389000,
        401000,
        640,
        "Yes",
        None,
        None,
        "LEED Gold",
        "100% renewable electricity by 2030",
        "Limited assurance by Example Assurance LLP",
        None,
        esg_news="We have opened a new 1.2 million sq ft technology campus in Hyderabad "
        "with capacity for 9,000 employees.",
    ),
    Company(
        "SYN0000000003",
        "Kaverina Cement Works Ltd",
        "Manufacture of cement and clinker",
        "Pan-India",
        "Chennai",
        "Tamil Nadu",
        (9, 4),
        (0, 0),
        False,
        False,
        "GJ",
        48230000,
        46110000,
        2170350,
        1650000,
        "3.4 GJ per tonne of cement",
        3840000,
        410000,
        2950000,
        3010000,
        18400,
        "Yes",
        "Yes",
        "Yes",
        None,
        "reduce specific CO2 emissions by 20% by 2030",
        "Reasonable assurance of BRSR Core by Example Assurance LLP",
        None,
    ),
    Company(
        "SYN0000000004",
        "Lotuscare Hospitals Ltd",
        "Multi-specialty hospital chain",
        "4 states in India",
        "Hyderabad",
        "Telangana",
        (0, 22),
        (0, 0),
        False,
        True,
        "GJ",
        310500,
        296000,
        None,
        0,
        "1.9 GJ per bed-day",
        6200,
        58400,
        845000,
        812000,
        2210,
        None,
        None,
        None,
        None,
        None,
        None,
        "Water consumption data for 6 hospitals is estimated based on billing records.",
        esg_news="Lotuscare Hospitals has commissioned a new 400-bed hospital campus in "
        "Vijayawada.",
    ),
    Company(
        "SYN0000000005",
        "Indusmart Retail Ltd",
        "Retail chain of hypermarkets and supermarkets",
        "11 states in India",
        "Mumbai",
        "Maharashtra",
        (0, 148),
        (0, 0),
        False,
        True,
        "kWh",
        92000000,
        86500000,
        4600000,
        2100000,
        "28 kWh per sq ft of retail area",
        2900,
        71500,
        640000,
        610000,
        5400,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    ),
    Company(
        "SYN0000000006",
        "Coralbay Hotels Ltd",
        "Hotels and resorts",
        "9 states in India and 1 country",
        "Goa",
        "Goa",
        (0, 31),
        (0, 2),
        True,
        False,
        "GJ",
        264000,
        251000,
        79200,
        70300,
        "0.42 GJ per guest night",
        4100,
        39900,
        702000,
        688000,
        1960,
        "Yes",
        None,
        None,
        "GRIHA 4 star",
        "net zero by 2045",
        None,
        None,
    ),
    Company(
        "SYN0000000007",
        "Meridale Finance Bank Ltd",
        "Banking and financial services",
        "28 states and 8 union territories in India",
        "Kolkata",
        "West Bengal",
        (0, 1240),
        (0, 3),
        False,
        False,
        "GJ",
        198000,
        192500,
        9900,
        6400,
        "0.83 GJ per crore of turnover",
        2600,
        36700,
        455000,
        449000,
        820,
        "No",
        None,
        None,
        None,
        "carbon neutral operations by 2035",
        "Reasonable assurance of BRSR Core by Example Assurance LLP",
        None,
        esg_news="Meridale Finance Bank has achieved ISO 14001 certification for its "
        "head office campus.",
    ),
    Company(
        "SYN0000000008",
        "Velocitra Auto Components Ltd",
        "Manufacture of automobile components",
        "7 states in India and 2 countries",
        "Chakan",
        "Maharashtra",
        (14, 6),
        (2, 1),
        False,
        False,
        "GJ",
        1260000,
        1194000,
        378000,
        301000,
        "2.1 GJ per lakh of turnover",
        61200,
        172000,
        1180000,
        1150000,
        7300,
        "Yes",
        "Yes",
        "Yes",
        None,
        "net zero by 2050",
        None,
        None,
    ),
    Company(
        "SYN0000000009",
        "Northstarr Logistics Parks Ltd",
        "Development and leasing of warehousing and logistics parks",
        "5 states in India",
        "Ahmedabad",
        "Gujarat",
        (0, 27),
        (0, 0),
        False,
        True,
        "GJ",
        142000,
        133000,
        35500,
        30100,
        "0.011 GJ per sq ft",
        900,
        25600,
        210000,
        204000,
        640,
        None,
        None,
        None,
        None,
        "net zero by 2040",
        None,
        None,
        scanned=True,
    ),
    Company(
        "SYN0000000010",
        "Granitex Pharma Ltd",
        "Manufacture of pharmaceutical formulations",
        "12 states in India and 14 countries",
        "Vadodara",
        "Gujarat",
        (6, 3),
        (1, 1),
        False,
        False,
        "GJ",
        1845000,
        1712000,
        221400,
        160000,
        "4.6 GJ per crore of turnover",
        88300,
        201500,
        1660000,
        1590000,
        9900,
        "Yes",
        "Yes",
        None,
        None,
        "net zero by 2045",
        "Limited assurance by Example Assurance LLP",
        "Waste data for two contract sites is compiled manually.",
        split_energy_table=True,
        reversed_years=True,
    ),
]


# --------------------------------------------------------------------- PDF drawing --------


def new_page(doc: pymupdf.Document, number_hint: int) -> pymupdf.Page:
    page = doc.new_page(width=595, height=842)
    page.insert_text((40, 26), WATERMARK, fontsize=7, color=(0.6, 0, 0))
    page.insert_text((290, 820), str(number_hint), fontsize=8)
    return page


def put_text(page: pymupdf.Page, rect: pymupdf.Rect, text: str, size: float) -> None:
    """insert_textbox silently drops text that does not fit; fail loudly instead."""
    if not text:
        return
    for fs in (size, size - 1.5):
        if page.insert_textbox(rect, text, fontsize=fs) >= 0:
            return
    raise ValueError(f"text does not fit its box: {text!r}")


def para(page: pymupdf.Page, y: float, text: str, size: float = 9, height: float = 60) -> float:
    put_text(page, pymupdf.Rect(40, y, 555, y + height), text, size)
    return y + height


def table(
    page: pymupdf.Page,
    y: float,
    widths: list[float],
    rows: list[list[str]],
    size: float = 8,
    row_h: float = 18,
) -> float:
    """Draw a ruled table (so pdfplumber can find it) and return the y below it."""
    x0 = 40.0
    total_w = sum(widths)
    for r, row in enumerate(rows):
        top = y + r * row_h
        page.draw_line((x0, top), (x0 + total_w, top), width=0.5)
        x = x0
        for w, cell in zip(widths, row, strict=True):
            put_text(page, pymupdf.Rect(x + 3, top + 3, x + w - 3, top + row_h), cell, size)
            x += w
    bottom = y + len(rows) * row_h
    page.draw_line((x0, bottom), (x0 + total_w, bottom), width=0.5)
    x = x0
    for w in [0, *widths]:
        x += w
        page.draw_line((x, y), (x, bottom), width=0.5)
    return bottom + 10


def year_cols(c: Company, cur: str, prev: str) -> list[str]:
    return [prev, cur] if c.reversed_years else [cur, prev]


def build_pdf(c: Company, path: Path) -> None:
    doc = pymupdf.open()
    n = 0

    # 1 cover
    n += 1
    p = new_page(doc, n)
    para(
        p,
        120,
        f"{c.name}\n\nBusiness Responsibility and Sustainability Report\n"
        f"Financial Year 2024-25",
        size=16,
        height=200,
    )

    # 2 Section A
    n += 1
    c.pages["section_a"] = n
    p = new_page(doc, n)
    y = para(
        p,
        50,
        "SECTION A: GENERAL DISCLOSURES\n\nI. Details of the listed entity\n"
        f"Name of the listed entity: {c.name}\nSecurities identifier: {c.id}\n"
        f"Registered office: {c.hq_city}, {c.hq_state}",
        height=90,
    )
    y = para(
        p,
        y,
        "II. Details of business activities\n"
        f"Description of main activity: {c.sector_text}\n"
        f"Markets served: {c.markets}",
        height=60,
    )
    y = para(
        p,
        y,
        "III. Number of locations where plants and/or operations/offices of the "
        "entity are situated",
        height=30,
    )
    nat_total = sum(c.nat)
    intl_total = sum(c.intl)

    def cell(v: int, nil: bool) -> str:
        return "Nil" if (v == 0 and nil) else inr(v)

    rows = [
        ["Location", "Number of plants", "Number of offices", "Total"],
        ["National", inr(c.nat[0]), inr(c.nat[1]), inr(nat_total)],
        [
            "International",
            cell(c.intl[0], c.intl_nil_word),
            cell(c.intl[1], c.intl_nil_word),
            cell(intl_total, c.intl_nil_word),
        ],
    ]
    if c.total_row:
        rows.append(
            [
                "Total",
                inr(c.nat[0] + c.intl[0]),
                inr(c.nat[1] + c.intl[1]),
                inr(nat_total + intl_total),
            ]
        )
    table(p, y, [160, 110, 110, 110], rows)

    # 3 governance filler (no target keywords)
    n += 1
    p = new_page(doc, n)
    para(
        p,
        50,
        "SECTION B: MANAGEMENT AND PROCESS DISCLOSURES\n\nThe Board has adopted "
        "policies covering each of the nine principles of the National Guidelines on "
        "Responsible Business Conduct. Policies are reviewed periodically by the "
        "Sustainability Committee of the Board and are available on the entity's website.",
        height=200,
    )

    # energy table (possibly split)
    unit = c.energy_unit
    hdr = [
        "Parameter (in " + unit + ")",
        *year_cols(c, "FY 2024-25 (Current)", "FY 2023-24 (Previous)"),
    ]
    ren_cur = "Nil" if c.renewable is None else inr(c.renewable)
    ren_prev = inr(c.renewable_prev) if c.renewable_prev else "Nil"
    nonren = c.total_energy - (c.renewable or 0)
    nonren_prev = c.total_energy_prev - c.renewable_prev
    ren_rows = [
        hdr,
        ["From renewable sources", "", ""],
        ["Total electricity consumption (A)", *year_cols(c, ren_cur, ren_prev)],
        ["Total energy consumed from renewable sources (A+B+C)", *year_cols(c, ren_cur, ren_prev)],
        ["From non-renewable sources", "", ""],
        [
            "Total energy consumed from non-renewable sources (D+E+F)",
            *year_cols(c, inr(nonren), inr(nonren_prev)),
        ],
    ]
    total_rows = [
        [
            "Total energy consumption (A+B+C+D+E+F)",
            *year_cols(c, inr(c.total_energy), inr(c.total_energy_prev)),
        ],
        ["Energy intensity", *year_cols(c, c.intensity, "-")],
    ]
    widths = [255, 120, 120]
    n += 1
    c.pages["energy_ren"] = n
    p = new_page(doc, n)
    y = para(
        p,
        50,
        "SECTION C: PRINCIPLE WISE PERFORMANCE DISCLOSURE\nPRINCIPLE 6: Businesses "
        "should respect and make efforts to protect and restore the environment\n"
        "Essential Indicator 1. Details of total energy consumption and energy intensity",
        height=60,
    )
    if c.split_energy_table:
        table(p, y, widths, ren_rows)
        n += 1
        c.pages["energy_total"] = n
        p = new_page(doc, n)
        y = para(p, 50, "(continued from previous page)", height=20)
        y = table(p, y, widths, [hdr, *total_rows])
    else:
        y = table(p, y, widths, ren_rows + total_rows)
        c.pages["energy_total"] = n
        n += 1
        p = new_page(doc, n)
        y = 50
    c.pages["env"] = n
    y = para(p, y, "Essential Indicator 7. Greenhouse gas emissions", height=20)
    y = table(
        p,
        y,
        [215, 120, 80, 80],
        [
            ["Parameter", "Unit", "FY 2024-25", "FY 2023-24"],
            ["Total Scope 1 emissions", "Metric tonnes of CO2 equivalent", inr(c.scope1), "-"],
            ["Total Scope 2 emissions", "Metric tonnes of CO2 equivalent", inr(c.scope2), "-"],
        ],
        row_h=24,
    )
    y = para(p, y, "Essential Indicator 3. Water", height=20)
    y = table(
        p,
        y,
        widths,
        [
            ["Parameter", "FY 2024-25", "FY 2023-24"],
            ["Total volume of water withdrawal (in kilolitres)", inr(c.water), inr(c.water_prev)],
        ],
    )
    y = para(p, y, "Essential Indicator 9. Waste management", height=20)
    table(
        p,
        y,
        widths,
        [
            ["Parameter", "FY 2024-25", "FY 2023-24"],
            ["Total waste generated (in metric tonnes)", inr(c.waste), "-"],
        ],
    )

    # certifications, targets, assurance
    n += 1
    c.pages["certs"] = n
    p = new_page(doc, n)
    lines = ["Certifications, targets and assurance", ""]
    if c.iso_14001 == "Yes":
        lines.append(
            "Our manufacturing and operating sites are certified to ISO 14001."
            if c.nat[0]
            else "Our principal operating sites are certified to ISO 14001."
        )
    elif c.iso_14001 == "No":
        lines.append("None of our branches or offices are certified to ISO 14001 at present.")
    if c.iso_45001 == "Yes":
        lines.append("All plants hold ISO 45001 certification for occupational health and safety.")
    if c.iso_50001 == "Yes":
        lines.append("Energy management systems at our plants are certified to ISO 50001.")
    if c.green:
        lines.append(f"Our flagship buildings hold {c.green} green building certification.")
    if c.targets:
        lines.append(f"The Company has committed to {c.targets}.")
    if c.assurance:
        lines.append(f"Independent assessment: {c.assurance}.")
    else:
        lines.append("The BRSR has not been independently assessed for this financial year.")
    if c.data_note:
        lines.append(c.data_note)
    para(p, 50, "\n".join(lines), height=300)

    if c.scanned:
        doc = rasterize(doc)
    doc.set_metadata(
        {
            "title": f"{c.name} BRSR FY2024-25 (synthetic)",
            "author": "synthetic",
            "producer": "make_mock_data.py",
            "creator": "make_mock_data.py",
            "creationDate": FIXED_DATE,
            "modDate": FIXED_DATE,
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path, garbage=4, deflate=True, no_new_id=True)
    doc.close()


def rasterize(doc: pymupdf.Document) -> pymupdf.Document:
    """Turn every page into an image-only page (a 'scanned' filing with no text layer)."""
    out = pymupdf.open()
    for page in doc:
        pix = page.get_pixmap(dpi=110, colorspace=pymupdf.csGRAY)
        newp = out.new_page(width=page.rect.width, height=page.rect.height)
        newp.insert_image(newp.rect, stream=pix.tobytes("png"))
    doc.close()
    return out


# --------------------------------------------------------------------- labels -------------


def labels_for(c: Company, file_hash: str) -> dict[str, Any]:
    pa, pe, pt, pv, pc = (
        c.pages["section_a"],
        c.pages["energy_ren"],
        c.pages["energy_total"],
        c.pages["env"],
        c.pages["certs"],
    )
    nil = c.intl_nil_word and sum(c.intl) == 0
    f: dict[str, Any] = {
        "sector": {"status": "found", "value": c.sector_text, "page": pa},
        "states_countries_of_operation": {"status": "found", "value": c.markets, "page": pa},
        "facility_count_national": {"status": "found", "value": inr(sum(c.nat)), "page": pa},
        "facility_count_international": {
            "status": "found",
            "value": "Nil" if nil else inr(sum(c.intl)),
            "page": pa,
        },
        "total_energy_consumption": {
            "status": "found",
            "value": inr(c.total_energy),
            "unit": c.energy_unit,
            "page": pt,
            "prev_year_value": inr(c.total_energy_prev),
        },
        "renewable_energy_consumption": (
            {"status": "found", "value": "Nil", "unit": c.energy_unit, "page": pe}
            if c.renewable is None
            else {
                "status": "found",
                "value": inr(c.renewable),
                "unit": c.energy_unit,
                "page": pe,
                "prev_year_value": inr(c.renewable_prev),
            }
        ),
        "energy_intensity": {
            "status": "found",
            "value": c.intensity.split(" ")[0],
            "unit": c.intensity.split(" ", 1)[1],
            "page": pt,
        },
        "scope1_emissions": {
            "status": "found",
            "value": inr(c.scope1),
            "unit": "tCO2e",
            "page": pv,
        },
        "scope2_emissions": {
            "status": "found",
            "value": inr(c.scope2),
            "unit": "tCO2e",
            "page": pv,
        },
        "water_withdrawal": {
            "status": "found",
            "value": inr(c.water),
            "unit": "kL",
            "page": pv,
            "prev_year_value": inr(c.water_prev),
        },
        "waste_generated": {"status": "found", "value": inr(c.waste), "unit": "t", "page": pv},
    }
    if c.total_row:
        f["facility_count_total"] = {
            "status": "found",
            "value": inr(sum(c.nat) + sum(c.intl)),
            "page": pa,
        }
        f["facility_count_plants"] = {
            "status": "found",
            "value": inr(c.nat[0] + c.intl[0]),
            "page": pa,
        }
        f["facility_count_offices"] = {
            "status": "found",
            "value": inr(c.nat[1] + c.intl[1]),
            "page": pa,
        }
    else:
        for k in ("facility_count_total", "facility_count_plants", "facility_count_offices"):
            f[k] = {"status": "not_disclosed"}
    for key, val in (
        ("iso_14001", c.iso_14001),
        ("iso_45001", c.iso_45001),
        ("iso_50001", c.iso_50001),
    ):
        f[key] = (
            {"status": "found", "value": val, "page": pc} if val else {"status": "not_disclosed"}
        )
    for key, val in (
        ("green_building_certification", c.green),
        ("sustainability_targets", c.targets),
        ("assurance_status", c.assurance),
        ("data_collection_notes", c.data_note),
    ):
        f[key] = (
            {"status": "found", "value": val, "page": pc} if val else {"status": "not_disclosed"}
        )
    return {
        "file_hash": file_hash,
        "labelled_by": "generator (synthetic ground truth)",
        "fields": f,
    }


# --------------------------------------------------------------------- ESG pages ----------


def esg_html(c: Company, version: int) -> str:
    news = f"<p>{c.esg_news}</p>" if (version >= 2 and c.esg_news) else ""
    return (
        f"<html><head><title>{c.name} - Sustainability</title></head><body>"
        f"<nav>Home | Investors | Sustainability</nav><main><h1>Sustainability at "
        f"{c.name}</h1><p>{WATERMARK}.</p><p>We report our environmental performance "
        f"each year in our Business Responsibility and Sustainability Report.</p>{news}"
        f"<p>Last updated: {'1 December 2026' if version >= 2 else '1 July 2026'}</p>"
        f"</main><footer>(c) 2026 {c.name}</footer></body></html>"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--esg-version", type=int, default=1, choices=[1, 2])
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    rows = []
    for c in COMPANIES:
        pdf = MOCK / "filings" / f"{c.id}_{FY}.pdf"
        build_pdf(c, pdf)
        file_hash = hashlib.sha256(pdf.read_bytes()).hexdigest()
        LABELS.mkdir(parents=True, exist_ok=True)
        (LABELS / f"{c.id}_{FY}.json").write_text(
            json.dumps(labels_for(c, file_hash), indent=2) + "\n", encoding="utf-8"
        )
        web = MOCK / "web" / c.id
        web.mkdir(parents=True, exist_ok=True)
        (web / "esg.html").write_text(esg_html(c, args.esg_version), encoding="utf-8")
        rows.append(
            {
                "name": c.name,
                "ticker": "",
                "isin": c.id,
                "sector": "",
                "hq_city": c.hq_city,
                "hq_state": c.hq_state,
                "website": f"https://{c.id.lower()}.example",
                "esg_page_url": f"http://127.0.0.1:{args.port}/{c.id}/esg.html",
                "fiscal_year": FY,
                "doc_type": "BRSR",
                "filing_url": f"https://filings.example/{c.id}_{FY}.pdf",
                "local_path": f"filings/{c.id}_{FY}.pdf",
            }
        )
        print(f"{c.id} {c.name}: {pdf.name} sha256={file_hash[:12]} pages={c.pages}")
    with (MOCK / "universe.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"ESG pages at version {args.esg_version}; universe: {MOCK / 'universe.csv'}")


if __name__ == "__main__":
    main()
