from decimal import Decimal as D

import pytest

from helpers import NOW, FakeProvider, ev, evmap, signal
from radar.briefs.context import build_allowed_numbers, build_context, map_pain_points
from radar.briefs.generator import (
    BriefProse,
    generate_brief_prose,
    generate_draft,
    render_brief_markdown,
)
from radar.briefs.validation import (
    AllowedNumbers,
    check_module_mentions,
    check_numbers,
    draft_body_words,
    validate_brief_text,
    validate_draft,
)
from radar.briefs.value_props import load_value_props, parse_value_props
from radar.config import PROJECT_ROOT
from radar.llm.client import LLMClient
from radar.usage import InMemoryUsage

VP = """# Facilio value props
<!-- approved_by: someone-in-a-comment -->
approved_by: Test Owner
approved_on: 2026-12-01

## Module: Energy Analytics
- source: https://example.test/energy
- needs: energy_management
- claim: Tracks energy use across sites.

## Module: Maintenance Suite
- source: https://example.test/maintenance
- needs: maintenance_compliance, audit_trail

## Module: No Source Module
- needs: energy_management

## Case study: Fictional test study
- url: https://example.test/case
- needs: energy_management
- text: A fictional summary used only in tests.

## Case study: No URL study
- needs: energy_management
"""


def vp():
    return parse_value_props(VP)


def account():
    return evmap(
        ev("sector", value="Real estate development", page=2, id=1),
        ev("facility_count_national", value="62", numeric=62, page=2, id=3),
        ev("facility_count_international", value="Nil", numeric=0, page=2, id=4),
        ev(
            "total_energy_consumption",
            value="7,38,000",
            numeric=738000,
            unit="GJ",
            page=3,
            id=5,
            quote="Total energy consumption 7,38,000 GJ",
        ),
        ev("renewable_energy_consumption", value="73,800", numeric=73800, unit="GJ", page=3, id=6),
        ev("iso_14001", status="not_found"),
        ev("assurance_status", value="Reasonable assurance by X LLP", page=5, id=7),
        ev("sustainability_targets", value="net zero by 2040", page=5, id=8),
    )


def ctx(value_props=None):
    return build_context(
        company_name="Acme Realty",
        fiscal_year="FY2024-25",
        filing_url="https://example.test/brsr.pdf",
        evidence=account(),
        signal=signal("esg_report_released", id=9, title="Acme releases FY25 BRSR report"),
        value_props=value_props or vp(),
    )


# ------------------------------------------------------------------ value props ----------


def test_parse_value_props() -> None:
    v = vp()
    assert v.approved and v.approved_by == "Test Owner"
    assert v.module_names == ["Energy Analytics", "Maintenance Suite"]
    assert [c.title for c in v.case_studies] == ["Fictional test study"]
    assert any("No Source Module" in p for p in v.problems)
    assert any("No URL study" in p for p in v.problems)
    assert v.modules_for({"audit_trail"})[0].name == "Maintenance Suite"
    assert v.case_study_for({"data_collection"}) is None


def test_unapproved_and_missing_files(tmp_path) -> None:
    assert not parse_value_props("## Module: X\n- source: https://x.test\n").approved
    assert not load_value_props(tmp_path / "missing.md").approved
    shipped = load_value_props(PROJECT_ROOT / "docs" / "facilio_value_props.md")
    # Every shipped module/case study must cite a page on facilio.com, with no parse problems.
    assert shipped.approved and shipped.modules and not shipped.problems
    for m in shipped.modules:
        assert m.source.startswith("https://facilio.com/") and m.claims and m.needs
    assert all(c.url.startswith("https://facilio.com/case-study/") for c in shipped.case_studies)


def test_unknown_needs_reported() -> None:
    v = parse_value_props(
        "approved_by: a\napproved_on: b\n## Module: M\n"
        "- source: https://x.test\n- needs: world_peace, audit_trail\n"
    )
    assert v.modules[0].needs == ("audit_trail",)
    assert any("world_peace" in p for p in v.problems)


# ------------------------------------------------------------------ context --------------


def test_pain_points_and_modules() -> None:
    c = ctx()
    needs = [p.need for p in c.pain_points]
    assert needs == ["energy_management", "maintenance_compliance", "audit_trail"]
    assert c.pain_points[0].text == "High energy use (205 GWh) with only 10% renewable"
    assert [m.name for m in c.modules] == ["Energy Analytics", "Maintenance Suite"]
    assert c.case_study is not None and c.case_study.url == "https://example.test/case"
    assert set(c.evidence_ids) >= {3, 4, 5, 6, 7}


def test_pain_points_not_triggered_without_evidence() -> None:
    assert map_pain_points({}) == []
    low = evmap(ev("total_energy_consumption", value="1000", numeric=1000, unit="GJ"))
    assert map_pain_points(low) == []
    nonren = evmap(ev("total_energy_consumption", value="900000", numeric=900000, unit="GJ"))
    assert map_pain_points(nonren)[0].text.endswith("renewable share not disclosed")


def test_snapshot_cites_pages_and_flags() -> None:
    c = ctx()
    cites = [f.cite() for f in c.snapshot]
    assert cites[1] == "62 facilities (national + international) (p.2)"
    assert cites[2] == "Total energy 205 GWh (738,000 GJ) (p.3)"
    assert cites[3].startswith("Renewable share 10%")
    assert cites[4] == "Certifications: none found in the filing"


def test_markdown_section_order_and_case_study() -> None:
    c = ctx()
    md = render_brief_markdown(
        c, BriefProse(opening_line="Saw your BRSR.", discovery_questions=["a?", "b?", "c?"])
    )
    order = [
        "## Snapshot",
        "## Likely pain points",
        "## Fitting Facilio modules",
        "## Opening line",
        "## Discovery questions",
        "## Relevant case study",
    ]
    positions = [md.index(h) for h in order]
    assert positions == sorted(positions)
    no_cs = render_brief_markdown(ctx(parse_value_props(VP.split("## Case study")[0])), None)
    assert "## Relevant case study" not in no_cs


# ------------------------------------------------------------------ numbers --------------


def allowed() -> AllowedNumbers:
    return ctx().allowed


@pytest.mark.parametrize(
    "text",
    [
        "Your filing reports 205 GWh of energy use.",
        "Energy use was 7,38,000 GJ in FY2024-25.",
        "That is 738,000 GJ.",
        "About 205.0 GWh",
        "Only 10% renewable.",
        "Across 62 facilities.",
        "Net zero by 2040.",
        "ISO 14001 and Scope 2 are mentioned.",
        "Your FY25 BRSR report came out on 7 Dec.",
        "Roughly 7.38 lakh GJ.",
    ],
)
def test_numbers_backed(text: str) -> None:
    rep = check_numbers(text, allowed())
    assert rep.ok, rep.errors


@pytest.mark.parametrize(
    "text",
    [
        "Your filing reports 210 GWh of energy use.",  # wrong value
        "Energy use was 205 GJ.",  # right number, wrong unit
        "You could save 20% on energy.",  # invented statistic
        "Book a 30 minute call.",  # unbacked number
        "About 205.4 GWh",  # more precision than the evidence supports
        "Across 63 facilities.",
    ],
)
def test_numbers_rejected(text: str) -> None:
    assert not check_numbers(text, allowed()).ok


def test_allowed_numbers_include_signal_and_fiscal_year() -> None:
    a = build_allowed_numbers(
        {}, signal("esg_report_released", title="Acme 3 new campuses"), "FY2024-25"
    )
    assert D(3) in a.plain and D(2024) in a.years and D(2025) in a.years and D(25) in a.years


# ------------------------------------------------------------------ draft rules ----------


GOOD_BODY = """Hi,

Your FY2024-25 BRSR reports 205 GWh of energy use across 62 facilities, with 10% from
renewable sources. Teams with that footprint often find it hard to keep maintenance and
energy data consistent between sites, especially once assurance is involved. Energy Analytics
is built to track energy use across sites in one place. Would you be open to a short call
next week to compare notes on how your team gathers this data today?

Best regards,"""


def test_draft_word_count_excludes_greeting_and_signoff() -> None:
    assert draft_body_words("Hi,\none two three\nBest regards,\nName Surname") == 3
    assert draft_body_words("one two") == 2


def test_validate_good_draft() -> None:
    rep = validate_draft(
        "Your 205 GWh energy footprint", GOOD_BODY, ["Energy Analytics"], allowed()
    )
    assert rep.ok, rep.errors


@pytest.mark.parametrize(
    ("subject", "body", "fragment"),
    [
        ("Hi", GOOD_BODY.replace("?", "."), "exactly one clear ask"),
        ("Hi", GOOD_BODY.replace("today?", "today? Or later?"), "exactly one clear ask"),
        ("Hi", GOOD_BODY + "\n" + " word" * 120, "must be under 100"),
        ("Hi", GOOD_BODY.replace("Hi,", "Hi [First Name],"), "placeholder"),
        ("Hi", GOOD_BODY.replace("next week", "at ravi@acme.test"), "email address"),
        ("Hi", GOOD_BODY.replace("is built", "is a revolutionary tool built"), "exaggerated"),
        ("Hi", GOOD_BODY.replace("Energy Analytics", "Facilio Carbon Copilot"), "approved list"),
        ("Hi", GOOD_BODY.replace("205 GWh", "250 GWh"), "not backed"),
        ("", GOOD_BODY, "empty subject"),
        ("x" * 91, GOOD_BODY, "subject longer"),
        ("Hi", "Hi,\nWould you be open to a short chat?\nBest regards,", "real data point"),
    ],
)
def test_validate_bad_drafts(subject: str, body: str, fragment: str) -> None:
    rep = validate_draft(subject, body, ["Energy Analytics"], allowed())
    assert not rep.ok
    assert any(fragment in e for e in rep.errors), rep.errors


def test_module_mentions() -> None:
    assert check_module_mentions("Facilio Energy Analytics helps.", ["Energy Analytics"]) == []
    assert check_module_mentions("Facilio's Energy Analytics helps.", ["Energy Analytics"]) == []
    assert check_module_mentions("Our Twin Module helps.", ["Energy Analytics"])
    assert check_module_mentions("Facilio\nBest regards", ["Energy Analytics"]) == []
    assert check_module_mentions("at Facilio we help", []) == []


def test_validate_brief_text() -> None:
    ok = validate_brief_text(
        "Your BRSR shows 205 GWh of energy.",
        ["How is data collected?", "Who owns maintenance?", "What next?"],
        ["Energy Analytics"],
        ["Energy Analytics"],
        allowed(),
    )
    assert ok.ok, ok.errors
    bad = validate_brief_text(
        "Save 30% now", ["Only one?"], ["Made Up"], ["Energy Analytics"], allowed()
    )
    joined = " ".join(bad.errors)
    assert "3 or 4 discovery questions" in joined and "not in approved list" in joined
    assert "not backed" in joined


# ------------------------------------------------------------------ generator loop -------


def _llm(answers):
    p = FakeProvider(answers)
    return LLMClient(p, default_model="m", usage=InMemoryUsage(), daily_limit=50), p


def test_generator_regenerates_with_errors_then_passes() -> None:
    bad = {
        "opening_line": "You could cut costs by 40% this year.",
        "discovery_questions": ["a?", "b?", "c?"],
    }
    good = {
        "opening_line": "Your BRSR reports 205 GWh of energy use.",
        "discovery_questions": [
            "How is energy data collected?",
            "Who runs maintenance?",
            "How do you prepare for assurance?",
        ],
    }
    llm, p = _llm([bad, good])
    out = generate_brief_prose(llm, ctx(), "{{FACTS}}\n{{MODULES}}\n{{COMPANY}}")
    assert out.passed and out.attempts == 2
    assert "failed validation" in p.prompts[1] and "40%" in p.prompts[1]


def test_generator_fails_after_two_regenerations() -> None:
    bad = {
        "opening_line": "You could cut costs by 40% this year.",
        "discovery_questions": ["a?", "b?", "c?"],
    }
    llm, p = _llm([bad, bad, bad])
    out = generate_brief_prose(llm, ctx(), "{{FACTS}}")
    assert not out.passed and out.attempts == 3 and len(p.prompts) == 3
    assert out.errors


def test_draft_generation_passes() -> None:
    llm, p = _llm([{"subject": "Your 205 GWh energy footprint", "body": GOOD_BODY}])
    prose = BriefProse(opening_line="x" * 12, discovery_questions=["a", "b", "c"])
    out = generate_draft(llm, ctx(), prose, "{{OPENING_LINE}} {{FACTS}}")
    assert out.passed, out.errors
    assert "x" * 12 in p.prompts[0]


def test_prompt_templates_exist_and_render() -> None:
    for name in ("brief_v1.md", "draft_v1.md", "classify_signal_v1.md"):
        assert (PROJECT_ROOT / "prompts" / name).exists()
    c = ctx()
    facts = c.facts_for_prompt()
    assert "Live signal (esg_report_released, 07 Dec 2026)" in facts
    assert NOW.year == 2026
