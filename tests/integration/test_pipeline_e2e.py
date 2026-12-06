"""End to end on Postgres: ingest → parse → extract (mocked LLM) → validate → score → signals →
priority → brief → draft → HubSpot (mocked) → eval. Every stage is re-run to prove idempotency."""

from __future__ import annotations

import json
from datetime import timedelta
from email.utils import format_datetime
from pathlib import Path

import pytest
from fakes import ESG_V1, ESG_V2, RSS_TEMPLATE, FakeHubSpot, llm_router
from sqlalchemy import func, select, text

from helpers import NOW, FakeProvider, FakeResponse, FakeSession
from radar.briefs.value_props import load_value_props
from radar.crm.hubspot import HubSpotClient
from radar.crm.sync import sync_hubspot
from radar.db.models import (
    Brief,
    Company,
    Draft,
    EsgSnapshot,
    ExtractedField,
    Filing,
    FitScore,
    PriorityScore,
    Signal,
)
from radar.db.repo import load_evidence
from radar.eval.labels import import_labels, load_label_files
from radar.eval.runner import run_eval
from radar.http import PoliteFetcher
from radar.ingest.filings import ingest_universe, read_universe
from radar.llm.client import DiskCache, LLMClient
from radar.pipeline import (
    PipelineError,
    brief_markdown_from_row,
    extract_filings,
    funnel,
    generate_brief_for,
    generate_draft_for,
    parse_filings,
    review_draft,
    score_fit_all,
    score_priority_all,
    validate_filings,
)
from radar.signals.classify import load_classify_prompt
from radar.signals.runner import run_signals
from radar.usage import DbUsage, InMemoryUsage

pytestmark = pytest.mark.integration

GOLDEN_REASON = (
    "Score 82: Real estate (p.2), 62 facilities (p.2), 41 GWh energy (p.3), no ISO 14001 "
    "found, 10% renewable (p.3), dated targets (p.5)."
)


def write_universe(tmp_path: Path, pdf: Path) -> Path:
    p = tmp_path / "universe.csv"
    p.write_text(
        "name,ticker,isin,sector,hq_city,hq_state,website,esg_page_url,fiscal_year,doc_type,"
        "filing_url,local_path\n"
        f"Fixture Realty Ltd,FIXR,INE000FIX001,Real estate,Pune,Maharashtra,"
        f"https://www.fixture-realty.test,https://fixture-realty.test/esg,FY2024-25,BRSR,"
        f"https://filings.example.test/fixr_brsr.pdf,{pdf}\n"
        "No Filing Ltd,NOF,,BFSI,,,,,,,,\n",
        encoding="utf-8",
    )
    return p


def make_llm(settings, sf, *, cache: bool = True) -> tuple[LLMClient, FakeProvider]:
    provider = FakeProvider(llm_router)
    provider.metered = False
    return (
        LLMClient(
            provider,
            default_model="fake-model",
            usage=DbUsage(sf),
            daily_limit=None,
            cache=DiskCache(settings.llm_cache_dir) if cache else None,
        ),
        provider,
    )


def news_fetcher(esg_html: str, pub_days_ago: float = 2) -> PoliteFetcher:
    pub = format_datetime(NOW - timedelta(days=pub_days_ago))

    def handler(method, url, kw):
        if url.endswith("/robots.txt"):
            return FakeResponse(404)
        if "news.google.com" in url:
            return FakeResponse(raw=RSS_TEMPLATE.format(pub=pub).encode())
        if url == "https://fixture-realty.test/esg":
            return FakeResponse(text_body=esg_html)
        raise AssertionError(url)

    return PoliteFetcher("UA", min_interval=0, session=FakeSession(handler))  # type: ignore[arg-type]


def test_full_pipeline(sf, settings, fixture_copy: Path, tmp_path: Path) -> None:
    universe = read_universe(write_universe(tmp_path, fixture_copy))

    # ---- ingest (twice: idempotent) --------------------------------------------------------
    for attempt in range(2):
        with sf() as s:
            res = ingest_universe(s, universe, filings_dir=settings.filings_dir, fetcher=None)
            s.commit()
        assert res.companies == 2 and not res.failed
        assert (res.filings_new, res.filings_existing) == ((1, 0) if attempt == 0 else (0, 1))
        assert res.skipped == ["No Filing Ltd: no filing_url/fiscal_year"]
    with sf() as s:
        filing = s.scalars(select(Filing)).one()
        assert filing.page_count == 5 and filing.has_text_layer
        assert Path(filing.file_path).parent == settings.filings_dir
        assert filing.file_path.endswith("INE000FIX001_FY2024-25.pdf")
        assert fixture_copy.exists()  # the original was copied, not moved

    # ---- parse (real OCR fallback: tesseract may be absent → page flagged) ------------------
    with sf() as s:
        p1 = parse_filings(s, list(s.scalars(select(Filing))), settings.text_cache_dir)
        p2 = parse_filings(s, list(s.scalars(select(Filing))), settings.text_cache_dir)
    assert p1.parsed == 1 and p1.pages == 5 and p2.cached == 1
    assert p1.ocr_pages + p1.ocr_failed_pages == 1  # only the image-only page needed OCR

    # ---- extract (mocked LLM), twice: second run is served from the cache -----------------
    llm, provider = make_llm(settings, sf)
    with sf() as s:
        ex = extract_filings(
            s,
            list(s.scalars(select(Filing))),
            llm=llm,
            prompts_dir=settings.prompts_dir,
            prompt_version="v1",
            cache_root=settings.text_cache_dir,
        )
        s.commit()
    assert ex.groups_called == 6 and not ex.failed and ex.stopped_reason is None
    calls_after_first = len(provider.prompts)
    with sf() as s:
        extract_filings(
            s,
            list(s.scalars(select(Filing))),
            llm=llm,
            prompts_dir=settings.prompts_dir,
            prompt_version="v1",
            cache_root=settings.text_cache_dir,
        )
        s.commit()
        n_rows = s.scalar(select(func.count(ExtractedField.id)))
    assert len(provider.prompts) == calls_after_first  # all cache hits
    assert n_rows == 21  # every field of every group, once (upsert)

    # ---- validate ---------------------------------------------------------------------------
    with sf() as s:
        v = validate_filings(s, list(s.scalars(select(Filing))), settings.text_cache_dir, None)
        s.commit()
        assert v.unvalidated_found == 0, [
            (r.field_name, r.validation_notes)
            for r in s.scalars(
                select(ExtractedField).where(
                    ExtractedField.status == "found", ExtractedField.validated.is_(False)
                )
            )
        ]
        ev = load_evidence(s, filing.id)
    assert ev["total_energy_consumption"].value_numeric == 147600
    assert ev["facility_count_international"].value_numeric == 0

    # ---- fit score (golden reason end to end), twice ----------------------------------------
    with sf() as s:
        companies = list(s.scalars(select(Company).order_by(Company.id)))
        f1 = score_fit_all(s, companies)
        s.commit()
        f2 = score_fit_all(s, companies)
        s.commit()
        fit = s.scalars(select(FitScore)).one()
        top = s.scalars(select(Company).where(Company.in_top25)).all()
    assert (f1.scored, f2.scored, f2.unchanged) == (1, 0, 1)
    assert f1.no_evidence == ["No Filing Ltd"]
    assert fit.fit_score == 82 and fit.tier == "A" and fit.reason == GOLDEN_REASON
    assert fit.breakdown["factors"][0]["evidence_ids"]  # evidence ids stored
    assert [c.name for c in top] == ["Fixture Realty Ltd"]

    # ---- priority before any signal: nurture -------------------------------------------------
    with sf() as s:
        pr = score_priority_all(s, list(s.scalars(select(Company))), NOW)
        s.commit()
    assert pr.by_priority == {"nurture": 1} and pr.unscored == ["No Filing Ltd"]

    # ---- signals: news + ESG baseline, then ESG change; reruns create no duplicates --------
    template = load_classify_prompt(settings.prompts_dir)
    with sf() as s:
        top25 = list(s.scalars(select(Company).where(Company.in_top25)))
        r1 = run_signals(
            s,
            top25,
            fetcher=news_fetcher(ESG_V1),
            llm=llm,
            template=template,
            adzuna=None,
            now=NOW,
            cache_dir=settings.http_cache_dir,
        )
        s.commit()
        r2 = run_signals(
            s,
            top25,
            fetcher=news_fetcher(ESG_V2),
            llm=llm,
            template=template,
            adzuna=None,
            now=NOW,
            cache_dir=settings.http_cache_dir,
        )
        s.commit()
        r3 = run_signals(
            s,
            top25,
            fetcher=news_fetcher(ESG_V2),
            llm=llm,
            template=template,
            adzuna=None,
            now=NOW,
            cache_dir=settings.http_cache_dir,
        )
        s.commit()
        sigs = s.scalars(select(Signal).order_by(Signal.id)).all()
        snapshots = s.scalar(select(func.count(EsgSnapshot.id)))
    assert not r1.errors and not r2.errors and not r3.errors
    assert (r1.new_signals, r1.irrelevant) == (1, 1)
    assert r2.new_signals == 1 and r2.duplicates == 2  # ESG change is new; news deduped
    assert r3.new_signals == 0 and r3.duplicates == 2
    assert [s_.source for s_ in sigs] == ["google_news", "google_news", "esg_diff"]
    assert sigs[1].signal_type == "irrelevant"
    assert snapshots == 2
    assert all(s_.timing_score is None for s_ in sigs)  # decayed timing is never stored
    assert any((settings.http_cache_dir / "news").rglob("*.xml"))  # raw responses cached

    # ---- priority with a live signal: act_now ------------------------------------------------
    with sf() as s:
        pr2 = score_priority_all(s, list(s.scalars(select(Company))), NOW)
        s.commit()
        prio = s.scalars(select(PriorityScore).order_by(PriorityScore.id.desc())).first()
    assert pr2.by_priority == {"act_now": 1}
    assert prio is not None and prio.timing_score is not None and prio.timing_score >= 50

    # ---- brief + draft -----------------------------------------------------------------------
    vp = load_value_props(settings.value_props_path)
    with sf() as s:
        company = s.scalars(select(Company).where(Company.in_top25)).one()
        b1 = generate_brief_for(
            s, company, llm=llm, value_props=vp, prompts_dir=settings.prompts_dir
        )
        s.commit()
        b2 = generate_brief_for(
            s, company, llm=llm, value_props=vp, prompts_dir=settings.prompts_dir
        )
        brief = s.get(Brief, b1["brief_id"])
        assert brief is not None
        d1 = generate_draft_for(s, brief, llm=llm, value_props=vp, prompts_dir=settings.prompts_dir)
        s.commit()
        d2 = generate_draft_for(s, brief, llm=llm, value_props=vp, prompts_dir=settings.prompts_dir)
        draft = s.get(Draft, d1["draft_id"])
        md = brief_markdown_from_row(s, brief)
    assert b1["status"] == "passed", b1 and b2["status"] == "exists"
    assert d1["status"] == "passed", d1 and d2["status"] == "exists"
    assert brief.matched_modules == ["Maintenance Suite"]  # only approved, need-matched
    assert brief.case_study is None  # none approved → section omitted
    assert [p["need"] for p in brief.pain_points] == ["audit_trail"]
    assert draft is not None and draft.status == "pending_review" and draft.word_count < 100
    assert "62 facilities (national + international) (p.2)" in md

    # ---- HubSpot sync (mocked), twice: one task only ----------------------------------------
    hub = FakeHubSpot()
    client = HubSpotClient(
        "tok",
        usage=InMemoryUsage(),
        daily_limit=100,
        session=FakeSession(hub),
        sleep=lambda _: None,  # type: ignore[arg-type]
        min_interval=0,
    )
    for _ in range(2):
        with sf() as s:
            sync = sync_hubspot(
                s,
                client,
                list(s.scalars(select(Company))),
                brief_renderer=lambda b, s=s: brief_markdown_from_row(s, b),
                now=NOW,
            )
            s.commit()
    assert hub.companies_created == 1 and len(hub.tasks) == 1
    props = hub.batch_updates[0]["inputs"][0]["properties"]
    assert props["radar_fit_score"] == "82" and props["radar_priority"] == "act_now"
    assert props["radar_last_trigger_date"] == NOW.date().isoformat()
    assert sync.tasks_existing == 1  # second run found the stored task id
    with sf() as s:
        assert s.get(Draft, d1["draft_id"]).hubspot_task_id == "901"  # type: ignore[union-attr]
        # Simulate a lost local id: the remote subject search prevents a duplicate.
        s.get(Draft, d1["draft_id"]).hubspot_task_id = None  # type: ignore[union-attr]
        s.commit()
        sync_hubspot(s, client, list(s.scalars(select(Company))), now=NOW)
        s.commit()
    assert len(hub.tasks) == 1

    # ---- human review ------------------------------------------------------------------------
    with sf() as s:
        review_draft(s, d1["draft_id"], "approved", "looks right", NOW)
        s.commit()
        f = funnel(s)
    assert f == {"accounts": 2, "scored": 1, "signalled": 1, "task_created": 1, "draft_approved": 1}

    # ---- eval against hand labels ------------------------------------------------------------
    labels_dir = settings.data_dir / "eval" / "labels"
    (labels_dir / "fixture.json").write_text(
        json.dumps(
            {
                "file_hash": filing.file_hash,
                "labelled_by": "test",
                "fields": {
                    "total_energy_consumption": {
                        "status": "found",
                        "value": "1,47,600",
                        "unit": "GJ",
                        "page": 3,
                        "prev_year_value": "1,20,000",
                    },
                    "facility_count_national": {"status": "found", "value": "62", "page": 2},
                    "iso_14001": {"status": "not_disclosed"},
                    "sustainability_targets": {
                        "status": "found",
                        "value": "net zero by 2040",
                        "page": 5,
                    },
                    "water_withdrawal": {
                        "status": "found",
                        "value": "4,00,000",
                        "unit": "kL",
                        "page": 3,
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    files = load_label_files(labels_dir)
    with sf() as s:
        assert import_labels(s, files) == {"files": 1, "labels": 5, "skipped_files": 0}
        assert import_labels(s, files)["labels"] == 5  # upsert, not duplicate
        s.commit()
        report = run_eval(s, files, prompt_version="v1", text_cache_root=settings.text_cache_dir)
        view = {
            r.field_name: r
            for r in s.execute(text("select * from eval_accuracy where prompt_version = 'v1'"))
        }
    assert report.n_docs == 1 and report.overall == 80.0
    assert report.models == ["fake-model", "rules"] or report.models == ["fake-model"]
    misses = report.misses()
    assert [(m.field_name, m.miss_reason) for m in misses] == [("water_withdrawal", "split_table")]
    assert float(view["total_energy_consumption"].value_accuracy) == 1.0
    assert float(view["water_withdrawal"].value_accuracy) == 0.0
    assert float(view["iso_14001"].status_accuracy) == 1.0
    assert view["sustainability_targets"].value_accuracy is None  # text not value-scored


def test_brief_refuses_unapproved_value_props(sf, settings) -> None:
    from radar.briefs.value_props import ValueProps

    with sf() as s:
        c = Company(name="X")
        s.add(c)
        s.flush()
        with pytest.raises(PipelineError, match="not approved"):
            generate_brief_for(
                s,
                c,
                llm=None,
                value_props=ValueProps(approved=False),
                prompts_dir=settings.prompts_dir,
            )
        with pytest.raises(PipelineError, match="not computed, not act_now"):
            generate_brief_for(
                s,
                c,
                llm=None,
                value_props=load_value_props(settings.value_props_path),
                prompts_dir=settings.prompts_dir,
            )


def test_quota_stop_keeps_progress(sf, settings, fixture_copy: Path, tmp_path: Path) -> None:
    """A daily ceiling hit mid-run stops cleanly; completed groups stay committed."""
    universe = read_universe(write_universe(tmp_path, fixture_copy))
    with sf() as s:
        ingest_universe(s, universe, filings_dir=settings.filings_dir, fetcher=None)
        s.commit()
        parse_filings(s, list(s.scalars(select(Filing))), settings.text_cache_dir)
    provider = FakeProvider(llm_router)
    llm = LLMClient(provider, default_model="fake-model", usage=InMemoryUsage(), daily_limit=2)
    with sf() as s:
        ex = extract_filings(
            s,
            list(s.scalars(select(Filing))),
            llm=llm,
            prompts_dir=settings.prompts_dir,
            prompt_version="v1",
            cache_root=settings.text_cache_dir,
        )
        s.commit()
        groups_done = s.scalar(select(func.count(func.distinct(ExtractedField.field_name))))
    assert ex.stopped_reason and "daily ceiling" in ex.stopped_reason
    # Two requests allowed: profile (2 fields) and facilities (5 fields) completed and stayed.
    assert ex.groups_called == 2 and groups_done == 7
