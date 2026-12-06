"""Dashboard queries and a headless render of every Streamlit page against the test DB."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from helpers import NOW
from radar.config import PROJECT_ROOT, get_settings
from radar.dashboard_data import (
    drafts_for_review,
    eval_accuracy_rows,
    evidence_rows,
    fit_detail,
    funnel_rows,
    ranked_rows,
    render_page_png,
    signal_rows,
)
from radar.db.models import (
    Brief,
    Company,
    Draft,
    EvalLabel,
    ExtractedField,
    Filing,
    FitScore,
    PriorityScore,
    Signal,
)
from radar.scoring.config import SCORING_VERSION

pytestmark = pytest.mark.integration


def seed(sf, pdf: Path) -> int:
    with sf() as s:
        c = Company(name="Fixture Realty Ltd", sector="Real estate", in_top25=True)
        s.add(c)
        s.flush()
        f = Filing(
            company_id=c.id,
            fiscal_year="FY2024-25",
            doc_type="BRSR",
            source_url="https://x.test/a.pdf",
            file_path=str(pdf),
            file_hash="h" * 64,
            page_count=5,
            has_text_layer=True,
        )
        s.add(f)
        s.flush()
        s.add_all(
            [
                ExtractedField(
                    filing_id=f.id,
                    field_name="total_energy_consumption",
                    value="1,47,600",
                    value_numeric=Decimal(147600),
                    unit="GJ",
                    status="found",
                    page=3,
                    quote="Total energy consumption 1,47,600 GJ",
                    confidence=Decimal("0.95"),
                    prompt_version="v1",
                    model="m",
                    validated=True,
                ),
                ExtractedField(
                    filing_id=f.id,
                    field_name="iso_14001",
                    status="not_found",
                    prompt_version="v1",
                    model="m",
                ),
                ExtractedField(
                    filing_id=f.id,
                    field_name="water_withdrawal",
                    value="5",
                    value_numeric=Decimal(5),
                    unit="kL",
                    status="found",
                    page=3,
                    quote="x",
                    prompt_version="v1",
                    model="m",
                    validated=False,
                    validation_notes="quote not found on page",
                ),
            ]
        )
        fit = FitScore(
            company_id=c.id,
            filing_id=f.id,
            fit_score=82,
            tier="A",
            breakdown={
                "factors": [
                    {
                        "factor": "sector",
                        "points": 15.0,
                        "max_points": 15.0,
                        "inputs": {},
                        "evidence_ids": [1],
                        "note": "",
                    }
                ]
            },
            reason="Score 82: ...",
            scoring_version=SCORING_VERSION,
        )
        s.add(fit)
        sig = Signal(
            company_id=c.id,
            signal_type="esg_report_released",
            title="BRSR out",
            url="https://news.test/a",
            source="google_news",
            published_at=NOW - timedelta(days=21),
            llm_confidence=Decimal(1),
            dedupe_key="k1",
        )
        junk = Signal(company_id=c.id, signal_type="irrelevant", title="x", dedupe_key="k2")
        s.add_all([sig, junk])
        s.flush()
        s.add(
            PriorityScore(
                company_id=c.id,
                fit_score_id=fit.id,
                timing_score=40,
                priority="nurture",
                top_signal_id=sig.id,
            )
        )
        b = Brief(
            company_id=c.id,
            signal_id=sig.id,
            snapshot=[{"text": "62 facilities", "pages": [2], "validated": True}],
            pain_points=[],
            matched_modules=[],
            validation_status="passed",
        )
        s.add(b)
        s.flush()
        s.add(
            Draft(
                brief_id=b.id,
                subject="Hi",
                body="Hi,\nbody?\nBest regards,",
                word_count=1,
                validation_status="passed",
            )
        )
        s.add(
            EvalLabel(
                filing_id=f.id,
                field_name="total_energy_consumption",
                true_value="1,47,600",
                true_numeric=Decimal(147600),
                true_status="found",
                true_page=3,
            )
        )
        s.commit()
        return c.id


def test_dashboard_queries(sf, fixture_pdf: Path) -> None:
    cid = seed(sf, fixture_pdf)
    with sf() as s:
        assert [r["count"] for r in funnel_rows(s)] == [1, 1, 1, 0, 0]
        ranked = ranked_rows(s, NOW)
        assert ranked[0]["fit_score"] == 82 and ranked[0]["priority"] == "nurture"
        assert ranked[0]["last_signal"].startswith("esg_report_released")
        filing, rows = evidence_rows(s, cid)
        by = {r["field"]: r for r in rows}
        assert by["iso_14001"]["value"] == "not found"  # missing shown explicitly
        assert by["water_withdrawal"]["validated"] == "WARNING: no"
        assert fit_detail(s, cid)["factors"][0]["factor"] == "sector"  # type: ignore[index]
        sigs = signal_rows(s, NOW)
        assert len(sigs) == 1 and sigs[0].timing_now == 40  # decayed on read
        assert len(signal_rows(s, NOW, include_irrelevant=True)) == 2
        assert len(drafts_for_review(s)) == 1
        acc = eval_accuracy_rows(s)
        assert acc and acc[0]["value"] == "100.0%"
        assert filing is not None
    png = render_page_png(str(fixture_pdf), 3)
    assert png is not None and png[:4] == b"\x89PNG"
    assert render_page_png(str(fixture_pdf), 99) is None
    assert render_page_png("missing.pdf", 1) is None


def test_streamlit_pages_render(sf, migrated, fixture_pdf: Path, monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    seed(sf, fixture_pdf)
    monkeypatch.setenv("DATABASE_URL", migrated)
    get_settings.cache_clear()
    try:
        app = str(PROJECT_ROOT / "dashboard" / "app.py")
        for page in [
            "Funnel",
            "Ranked accounts",
            "Account detail",
            "Signals",
            "Briefs & drafts",
            "Extraction quality",
        ]:
            at = AppTest.from_file(app, default_timeout=60)
            at.session_state["page"] = page
            at.run()
            assert not at.exception, (page, at.exception)
            assert at.header[0].value.startswith(page.split(" ")[0]), page
        # Approving a draft from the review page updates the DB (the only write).
        at = AppTest.from_file(app, default_timeout=60)
        at.session_state["page"] = "Briefs & drafts"
        at.run()
        at.button(key="a1").click().run()
        assert not at.exception
        with sf() as s:
            assert s.execute(text("select status from drafts")).scalar() == "approved"
    finally:
        get_settings.cache_clear()
