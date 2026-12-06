"""Google News RSS (no API key) for a company (CLAUDE.md 10.1)."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote_plus

import feedparser

NEWS_KEYWORDS = (
    "campus",
    "facility",
    "expansion",
    '"sustainability report"',
    "ESG",
    '"net zero"',
    "energy",
    "plant",
)


@dataclass(frozen=True)
class RawItem:
    title: str
    url: str | None
    published_at: datetime | None
    text: str = ""


def build_query(company_name: str) -> str:
    return f'"{company_name}" ({" OR ".join(NEWS_KEYWORDS)})'


def build_news_url(company_name: str) -> str:
    return (
        "https://news.google.com/rss/search?q="
        + quote_plus(build_query(company_name))
        + "&hl=en-IN&gl=IN&ceid=IN:en"
    )


def parse_feed(content: bytes | str) -> list[RawItem]:
    """Parse RSS bytes into items (newest first). Items without a title are dropped."""
    feed = feedparser.parse(content)
    items: list[RawItem] = []
    for entry in feed.entries:
        title = (entry.get("title") or "").strip()
        if not title:
            continue
        published = None
        parsed = entry.get("published_parsed") or entry.get("updated_parsed")
        if parsed:
            published = datetime.fromtimestamp(calendar.timegm(parsed), tz=UTC)
        items.append(
            RawItem(
                title=title,
                url=entry.get("link"),
                published_at=published,
                text=(entry.get("summary") or "")[:2000],
            )
        )
    items.sort(key=lambda i: i.published_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    return items
