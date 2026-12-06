from decimal import Decimal as D
from pathlib import Path

import pytest

from helpers import FakeProvider
from radar.config import PROJECT_ROOT
from radar.extract.extractor import (
    build_context,
    extract_group,
    fiscal_year_conflict,
    load_prompt,
    map_items,
    render_prompt,
)
from radar.extract.fields import FIELDS, GROUPS, fields_in_group
from radar.extract.schemas import ExtractedItem, GroupExtraction
from radar.llm.client import LLMClient
from radar.parse.pdf import extract_pages
from radar.usage import InMemoryUsage

PROMPTS = PROJECT_ROOT / "prompts"


def test_every_group_has_a_v1_prompt_with_placeholders() -> None:
    for g in GROUPS:
        text = load_prompt(PROMPTS, g, "v1")
        for ph in ("{{FIELDS}}", "{{PAGES}}", "{{FISCAL_YEAR}}"):
            assert ph in text, (g, ph)
    with pytest.raises(FileNotFoundError):
        load_prompt(PROMPTS, "energy", "v999")


def test_field_registry_is_consistent() -> None:
    names = [f.name for f in FIELDS]
    assert len(names) == len(set(names))
    assert "renewable_share_pct" not in names  # derived in code, never asked of the LLM
    with pytest.raises(KeyError):
        fields_in_group("nope")


def test_schema_rejects_found_without_evidence_and_guessed_values() -> None:
    with pytest.raises(ValueError):
        ExtractedItem(field_name="x", status="found", value="1", page=None, quote="1")
    with pytest.raises(ValueError):
        ExtractedItem(field_name="x", status="not_found", value="12")
    with pytest.raises(ValueError):
        ExtractedItem(field_name="x", status="found", value="1", page=1, quote="q" * 301)
    ok = ExtractedItem(field_name="x", status="not_disclosed", reason="not applicable")
    assert ok.value is None


@pytest.mark.parametrize(
    ("filing", "model", "conflict"),
    [
        ("FY2024-25", "FY 2024-25", False),
        ("FY2024-25", "2023-24", True),
        ("FY2024-25", None, False),
        ("FY2024-25", "FY25", False),
    ],
)
def test_fiscal_year_conflict(filing: str, model: str | None, conflict: bool) -> None:
    assert fiscal_year_conflict(filing, model) is conflict


def test_map_items_normalizes_and_handles_missing_duplicates_unknown() -> None:
    specs = fields_in_group("energy")
    items = [
        ExtractedItem(
            field_name="total_energy_consumption",
            status="found",
            value="41,000",
            unit="MWh",
            page=3,
            quote="Total 41,000 MWh",
            fiscal_year="FY 2024-25",
            confidence=0.9,
        ),
        ExtractedItem(
            field_name="scope1_emissions",
            status="found",
            value="10",
            unit="tCO2e",
            page=3,
            quote="Scope 1 10 tCO2e",
        ),
        ExtractedItem(
            field_name="scope1_emissions",
            status="found",
            value="11",
            unit="tCO2e",
            page=3,
            quote="Scope 1 11 tCO2e",
        ),
        ExtractedItem(
            field_name="renewable_energy_consumption",
            status="found",
            value="5",
            unit="GJ",
            page=3,
            quote="5 GJ",
            fiscal_year="2023-24",
        ),
        ExtractedItem(field_name="invented_field", status="found", value="1", page=1, quote="1"),
        ExtractedItem(
            field_name="energy_intensity", status="not_disclosed", reason="not applicable"
        ),
    ]
    out = {e.field_name: e for e in map_items(specs, items, "FY2024-25")}
    assert set(out) == {s.name for s in specs}
    total = out["total_energy_consumption"]
    assert total.status == "found" and total.value_numeric == D("147600.0")
    assert total.unit == "GJ" and total.value == "41,000"
    assert out["scope1_emissions"].status == "ambiguous"
    assert out["renewable_energy_consumption"].status == "ambiguous"
    assert "wrong_year" in (out["renewable_energy_consumption"].validation_notes or "")
    assert out["scope2_emissions"].status == "not_found"
    assert out["energy_intensity"].status == "not_disclosed"
    assert "not applicable" in (out["energy_intensity"].validation_notes or "")


def test_extract_group_end_to_end_with_fake_llm(fixture_pdf: Path) -> None:
    pages = {p.number: p for p in extract_pages(fixture_pdf, ocr=None)}
    answer = GroupExtraction(
        items=[
            ExtractedItem(
                field_name="total_energy_consumption",
                status="found",
                value="1,47,600",
                unit="GJ",
                page=3,
                quote="Total energy consumption (A+B+C+D+E+F) 1,47,600 GJ",
                fiscal_year="FY 2024-25",
                confidence=0.95,
            ),
        ]
    ).model_dump()
    provider = FakeProvider([answer])
    llm = LLMClient(provider, default_model="m", usage=InMemoryUsage(), daily_limit=10)
    template = load_prompt(PROMPTS, "energy", "v1")
    res = extract_group(
        group="energy",
        pages=pages,
        llm=llm,
        template=template,
        prompt_version="v1",
        file_hash="h",
        fiscal_year="FY2024-25",
    )
    assert res.llm_called and 3 in res.pages_sent
    by = {e.field_name: e for e in res.fields}
    assert by["total_energy_consumption"].value_numeric == D(147600)
    assert by["scope1_emissions"].status == "not_found"
    prompt = provider.prompts[0]
    assert "=== PAGE 3 ===" in prompt and "FY2024-25" in prompt
    assert "{{" not in prompt


def test_extract_group_dry_run_and_no_pages(fixture_pdf: Path) -> None:
    pages = {p.number: p for p in extract_pages(fixture_pdf, ocr=None)}
    res = extract_group(
        group="energy",
        pages=pages,
        llm=None,
        template="",
        prompt_version="v1",
        file_hash="h",
        fiscal_year="FY2024-25",
        dry_run=True,
    )
    assert res.pages_sent and not res.fields and not res.llm_called
    blank = {1: pages[1]}
    res2 = extract_group(
        group="certifications",
        pages=blank,
        llm=None,
        template="",
        prompt_version="v1",
        file_hash="h",
        fiscal_year="FY2024-25",
    )
    assert not res2.pages_sent
    assert {e.status for e in res2.fields} == {"not_found"}


def test_build_context_and_render(fixture_pdf: Path) -> None:
    pages = {p.number: p for p in extract_pages(fixture_pdf, ocr=None)}
    pages[3].tables_text = "A | B"
    ctx = build_context(pages, [2, 3])
    assert ctx.index("=== PAGE 2 ===") < ctx.index("=== PAGE 3 ===")
    assert "PAGE 3 TABLES" in ctx
    out = render_prompt(
        "{{FIELDS}}|{{FISCAL_YEAR}}|{{PAGES}}", fields_in_group("profile"), "FY2024-25", "CTX"
    )
    assert out.endswith("|FY2024-25|CTX") and "- sector (text)" in out
