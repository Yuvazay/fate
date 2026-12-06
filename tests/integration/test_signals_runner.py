"""Signal runner on Postgres: jobs path, quota stop, per-source error isolation, dry run."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select

from helpers import NOW, FakeResponse, FakeSession
from radar.db.models import Company, EsgSnapshot, Signal
from radar.http import PoliteFetcher
from radar.signals.jobs import AdzunaClient
from radar.signals.runner import run_signals
from radar.usage import InMemoryUsage

pytestmark = pytest.mark.integration

JOBS = {
    "results": [
        {
            "title": t,
            "company": {"display_name": "Acme Realty Ltd"},
            "redirect_url": f"https://adzuna.test/{i}",
            "created": "2026-12-01T10:00:00Z",
        }
        for i, t in enumerate(["Facility Manager", "Energy Manager", "Maintenance Lead HVAC"])
    ]
}


def companies(sf, n: int = 1) -> list[Company]:
    with sf() as s:
        rows = [
            Company(
                name="Acme Realty Ltd" if i == 0 else f"Beta {i} Ltd",
                in_top25=True,
                esg_page_url="https://acme.test/esg" if i == 0 else None,
            )
            for i in range(n)
        ]
        s.add_all(rows)
        s.commit()
        return rows


def adzuna(tmp_path, limit: int = 10) -> AdzunaClient:
    return AdzunaClient(
        "id",
        "key",
        usage=InMemoryUsage(),
        daily_limit=limit,
        cache_dir=tmp_path,
        user_agent="UA",
        session=FakeSession(lambda m, u, k: FakeResponse(payload=JOBS)),  # type: ignore[arg-type]
        today=date(2026, 12, 7),
    )


def fetcher(handler) -> PoliteFetcher:
    def route(m, u, kw):
        if u.endswith("/robots.txt"):
            return FakeResponse(404)
        return handler(u)

    return PoliteFetcher("UA", min_interval=0, session=FakeSession(route))  # type: ignore[arg-type]


def test_jobs_cluster_signal_and_dedupe(sf, tmp_path) -> None:
    cs = companies(sf)
    az = adzuna(tmp_path)
    for _ in range(2):
        with sf() as s:
            res = run_signals(
                s,
                [s.merge(c) for c in cs],
                fetcher=fetcher(lambda u: None),
                llm=None,
                template="",
                adzuna=az,
                now=NOW,
                cache_dir=tmp_path,
                sources=("jobs",),
            )
            s.commit()
    with sf() as s:
        sig = s.scalars(select(Signal)).one()
    assert sig.signal_type == "hiring_cluster" and float(sig.llm_confidence) == 1.0
    assert sig.title.startswith("3 facility/energy role opening(s)")
    assert res.duplicates == 1 and res.new_signals == 0


def test_quota_stop_is_clean(sf, tmp_path) -> None:
    cs = companies(sf, n=3)
    az = adzuna(tmp_path, limit=1)
    with sf() as s:
        res = run_signals(
            s,
            [s.merge(c) for c in cs],
            fetcher=fetcher(lambda u: None),
            llm=None,
            template="",
            adzuna=az,
            now=NOW,
            cache_dir=tmp_path,
            sources=("jobs",),
        )
        s.commit()
        n = s.scalar(select(func.count(Signal.id)))
    assert res.stopped_reason and "ceiling" in res.stopped_reason
    assert res.companies == 2 and n == 1  # progress from the first company is kept


def test_source_errors_are_isolated(sf, tmp_path) -> None:
    cs = companies(sf)

    def handler(url: str) -> FakeResponse:
        if "news.google.com" in url:
            return FakeResponse(500)
        raise RuntimeError("connection reset")

    with sf() as s:
        res = run_signals(
            s,
            [s.merge(c) for c in cs],
            fetcher=fetcher(handler),
            llm=None,
            template="",
            adzuna=adzuna(tmp_path),
            now=NOW,
            cache_dir=tmp_path,
        )
        s.commit()
        n = s.scalar(select(func.count(Signal.id)))
    assert any("news HTTP 500" in e for e in res.errors)
    assert any("esg: RuntimeError: connection reset" in e for e in res.errors)
    assert n == 1  # jobs still ran after the other sources failed


def test_robots_disallowed_is_skipped(sf, tmp_path) -> None:
    cs = companies(sf)

    def route(m, u, kw):
        if u.endswith("/robots.txt"):
            return FakeResponse(200, text_body="User-agent: *\nDisallow: /\n")
        raise AssertionError("must not fetch a disallowed page")

    f = PoliteFetcher("UA", min_interval=0, session=FakeSession(route))  # type: ignore[arg-type]
    with sf() as s:
        res = run_signals(
            s,
            [s.merge(c) for c in cs],
            fetcher=f,
            llm=None,
            template="",
            adzuna=None,
            now=NOW,
            cache_dir=tmp_path,
        )
    assert len(res.skipped) == 2 and all("robots.txt disallows" in x for x in res.skipped)


def test_dry_run_writes_nothing(sf, tmp_path) -> None:
    from fakes import ESG_V1, RSS_TEMPLATE

    cs = companies(sf)

    def handler(url: str) -> FakeResponse:
        if "news.google.com" in url:
            return FakeResponse(
                raw=RSS_TEMPLATE.format(pub="Sat, 05 Dec 2026 10:00:00 GMT").encode()
            )
        return FakeResponse(text_body=ESG_V1)

    with sf() as s:
        res = run_signals(
            s,
            [s.merge(c) for c in cs],
            fetcher=fetcher(handler),
            llm=None,
            template="",
            adzuna=adzuna(tmp_path),
            now=NOW,
            cache_dir=tmp_path,
            dry_run=True,
        )
        s.rollback()
        assert s.scalar(select(func.count(Signal.id))) == 0
        assert s.scalar(select(func.count(EsgSnapshot.id))) == 0
    assert any("would classify" in x for x in res.skipped)
    assert any("would query Adzuna" in x for x in res.skipped)
