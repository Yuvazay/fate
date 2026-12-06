"""Signal watcher for the top-25 accounts: news → ESG page diff → jobs (CLAUDE.md 10).

Raw responses are cached under ``data/http_cache`` so classification can be re-run without
re-fetching. Inserts are ON CONFLICT (dedupe_key) DO NOTHING. Decayed timing is never stored
on the signal row; it is recomputed on read.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from radar.db.models import Company, EsgSnapshot, Signal
from radar.db.repo import insert_signal
from radar.http import PoliteFetcher, RobotsDisallowedError
from radar.llm.base import QuotaExceededError
from radar.llm.client import LLMClient
from radar.scoring.config import MAX_SIGNAL_AGE_DAYS
from radar.signals.classify import classify_item
from radar.signals.dedupe import (
    canonicalize_url,
    esg_dedupe_key,
    is_near_duplicate,
    jobs_dedupe_key,
    news_dedupe_key,
)
from radar.signals.esg_diff import content_hash, extract_main_text, meaningful_additions
from radar.signals.jobs import AdzunaClient, AdzunaQuotaError, hiring_signal_type, relevant_postings
from radar.signals.news import SOURCE_LABEL, build_news_url, parse_feed

log = logging.getLogger(__name__)

MAX_NEWS_ITEMS_PER_COMPANY = 10
NEAR_DUP_WINDOW_DAYS = 7


@dataclass
class SignalSummary:
    companies: int = 0
    new_signals: int = 0
    duplicates: int = 0
    irrelevant: int = 0
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    stopped_reason: str | None = None


def _cache_raw(cache_dir: Path, kind: str, day: str, name: str, content: bytes) -> None:
    path = cache_dir / kind / day / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _recent_titles(s: Session, company_id: int, now: datetime) -> tuple[list[str], set[str]]:
    rows = s.scalars(select(Signal).where(Signal.company_id == company_id)).all()
    window = now - timedelta(days=NEAR_DUP_WINDOW_DAYS)
    titles = [r.title for r in rows if r.title and (r.published_at or r.detected_at) >= window]
    urls = {canonicalize_url(r.url) for r in rows if r.url}
    return titles, urls


def run_news(
    s: Session,
    company: Company,
    *,
    fetcher: PoliteFetcher,
    llm: LLMClient | None,
    template: str,
    now: datetime,
    cache_dir: Path,
    summary: SignalSummary,
    dry_run: bool,
    news_source: str = "bing",
) -> None:
    url = build_news_url(company.name, news_source)
    label = SOURCE_LABEL[news_source]
    resp = fetcher.get(url)
    if resp.status_code != 200:
        summary.errors.append(f"{company.name}: news HTTP {resp.status_code}")
        return
    _cache_raw(cache_dir, "news", now.date().isoformat(), f"{company.id}.xml", resp.content)
    titles, urls = _recent_titles(s, company.id, now)
    existing_keys = set(
        s.scalars(select(Signal.dedupe_key).where(Signal.company_id == company.id)).all()
    )
    max_age = timedelta(days=MAX_SIGNAL_AGE_DAYS)
    for item in parse_feed(resp.content)[:MAX_NEWS_ITEMS_PER_COMPANY]:
        if item.published_at and now - item.published_at > max_age:
            continue  # would score 0; do not spend quota on it
        key = news_dedupe_key(company.id, item.title)
        canon = canonicalize_url(item.url) if item.url else None
        if (
            key in existing_keys
            or (canon and canon in urls)
            or is_near_duplicate(item.title, titles)
        ):
            summary.duplicates += 1
            continue
        if dry_run or llm is None:
            summary.skipped.append(f"{company.name}: would classify {item.title[:60]!r}")
            continue
        cls = classify_item(
            llm,
            template,
            company=company.name,
            source=label,
            title=item.title,
            text=item.text,
            cache_key=key,
        )
        new_id = insert_signal(
            s,
            company_id=company.id,
            signal_type=cls.signal_type,
            title=item.title,
            url=item.url,
            source=label,
            published_at=item.published_at,
            llm_confidence=Decimal(str(cls.confidence)),
            summary=cls.summary,
            dedupe_key=key,
        )
        existing_keys.add(key)
        titles.append(item.title)
        if canon:
            urls.add(canon)
        if new_id is None:
            summary.duplicates += 1
        elif cls.signal_type == "irrelevant":
            summary.irrelevant += 1
        else:
            summary.new_signals += 1


def run_esg_diff(
    s: Session,
    company: Company,
    *,
    fetcher: PoliteFetcher,
    llm: LLMClient | None,
    template: str,
    now: datetime,
    cache_dir: Path,
    summary: SignalSummary,
    dry_run: bool,
) -> None:
    if not company.esg_page_url:
        return
    resp = fetcher.get(company.esg_page_url)
    if resp.status_code != 200:
        summary.errors.append(f"{company.name}: ESG page HTTP {resp.status_code}")
        return
    _cache_raw(cache_dir, "esg", now.date().isoformat(), f"{company.id}.html", resp.content)
    text = extract_main_text(resp.text)
    new_hash = content_hash(text)
    prev = s.scalars(
        select(EsgSnapshot)
        .where(EsgSnapshot.company_id == company.id, EsgSnapshot.url == company.esg_page_url)
        .order_by(EsgSnapshot.fetched_at.desc(), EsgSnapshot.id.desc())
    ).first()
    if prev is not None and prev.content_hash == new_hash:
        return
    if dry_run:
        summary.skipped.append(f"{company.name}: ESG page changed or first snapshot (dry run)")
        return
    additions = meaningful_additions(prev.text, text) if prev is not None else []
    if prev is not None and additions:
        if llm is None:
            summary.skipped.append(f"{company.name}: ESG change not classified (no LLM)")
            return
        key = esg_dedupe_key(company.id, company.esg_page_url, new_hash)
        added = "\n".join(additions)
        cls = classify_item(
            llm,
            template,
            company=company.name,
            source="esg_page_change",
            title=f"Change on {company.esg_page_url}",
            text=added,
            cache_key=key,
        )
        new_id = insert_signal(
            s,
            company_id=company.id,
            signal_type=cls.signal_type,
            title=f"ESG page update: {additions[0][:120]}",
            url=company.esg_page_url,
            source="esg_diff",
            published_at=now,
            llm_confidence=Decimal(str(cls.confidence)),
            summary=cls.summary,
            dedupe_key=key,
        )
        if new_id is not None and cls.signal_type != "irrelevant":
            summary.new_signals += 1
        elif new_id is not None:
            summary.irrelevant += 1
    s.add(
        EsgSnapshot(
            company_id=company.id, url=company.esg_page_url, content_hash=new_hash, text=text
        )
    )


def run_jobs(
    s: Session,
    company: Company,
    *,
    adzuna: AdzunaClient,
    now: datetime,
    summary: SignalSummary,
    dry_run: bool,
) -> None:
    if dry_run:
        summary.skipped.append(f"{company.name}: would query Adzuna")
        return
    postings = relevant_postings(company.name, adzuna.search(company.id, company.name))
    signal_type = hiring_signal_type(len(postings))
    if signal_type is None:
        return
    latest = max((p.created for p in postings if p.created), default=None)
    roles = "; ".join(sorted({p.title for p in postings})[:5])
    new_id = insert_signal(
        s,
        company_id=company.id,
        signal_type=signal_type,
        title=f"{len(postings)} facility/energy role opening(s): {roles}"[:300],
        url=postings[0].url,
        source="adzuna",
        published_at=latest or now,
        llm_confidence=Decimal(1),
        summary=f"{len(postings)} relevant openings on Adzuna",
        dedupe_key=jobs_dedupe_key(company.id, signal_type, now.date()),
    )
    if new_id is None:
        summary.duplicates += 1
    else:
        summary.new_signals += 1


def run_signals(
    s: Session,
    companies: list[Company],
    *,
    fetcher: PoliteFetcher,
    llm: LLMClient | None,
    template: str,
    adzuna: AdzunaClient | None,
    now: datetime,
    cache_dir: Path,
    sources: tuple[str, ...] = ("news", "esg", "jobs"),
    dry_run: bool = False,
    news_source: str = "bing",
) -> SignalSummary:
    """Run each source for each company. Stops cleanly (keeping progress) on a quota stop."""
    summary = SignalSummary()
    for company in companies:
        summary.companies += 1
        steps = []
        if "news" in sources:
            steps.append(
                (
                    "news",
                    lambda c=company: run_news(
                        s,
                        c,
                        fetcher=fetcher,
                        llm=llm,
                        template=template,
                        now=now,
                        cache_dir=cache_dir,
                        summary=summary,
                        dry_run=dry_run,
                        news_source=news_source,
                    ),
                )
            )
        if "esg" in sources:
            steps.append(
                (
                    "esg",
                    lambda c=company: run_esg_diff(
                        s,
                        c,
                        fetcher=fetcher,
                        llm=llm,
                        template=template,
                        now=now,
                        cache_dir=cache_dir,
                        summary=summary,
                        dry_run=dry_run,
                    ),
                )
            )
        if "jobs" in sources and adzuna is not None:
            steps.append(
                (
                    "jobs",
                    lambda c=company: run_jobs(
                        s, c, adzuna=adzuna, now=now, summary=summary, dry_run=dry_run
                    ),
                )
            )
        for name, step in steps:
            try:
                with s.begin_nested():  # a failed source rolls back only its own writes
                    step()
            except (QuotaExceededError, AdzunaQuotaError) as exc:
                summary.stopped_reason = str(exc)
                return summary
            except RobotsDisallowedError as exc:
                summary.skipped.append(f"{company.name} {name}: {exc}")
            except Exception as exc:  # one bad source must not stop the run
                log.exception("signal source %s failed for %s", name, company.name)
                summary.errors.append(f"{company.name} {name}: {type(exc).__name__}: {exc}")
    return summary
