"""News RSS for a company (CLAUDE.md 10.1). No API key.

Sources:
- ``bing`` (default): Bing News RSS. Its robots.txt allows ``/news/search`` (checked
  2026-12-07). Item links are Bing redirect URLs; the article URL is unwrapped from the
  ``url`` parameter so dedupe and the dashboard use the publisher's URL.
- ``google_news``: kept for reference, but news.google.com/robots.txt disallows
  ``/rss/search`` for all bots, so the polite fetcher skips it (hard rule 8).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qs, quote_plus, urlsplit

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
NEWS_SOURCES = ("bing", "google_news")
SOURCE_LABEL = {"bing": "bing_news", "google_news": "google_news"}


@dataclass(frozen=True)
class RawItem:
    title: str
    url: str | None
    published_at: datetime | None
    text: str = ""


def build_query(company_name: str) -> str:
    return f'"{company_name}" ({" OR ".join(NEWS_KEYWORDS)})'


def build_news_url(company_name: str, source: str = "bing") -> str:
    """Search-feed URL for ``company_name`` on ``source`` (India edition)."""
    q = quote_plus(build_query(company_name))
    if source == "bing":
        return f"https://www.bing.com/news/search?format=rss&q={q}&setmkt=en-IN"
    if source == "google_news":
        return f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
    raise ValueError(f"unknown news source {source!r}; choose from {NEWS_SOURCES}")


def unwrap_link(link: str | None) -> str | None:
    """Return the publisher URL inside a Bing ``apiclick.aspx?...&url=...`` redirect."""
    if not link:
        return link
    parts = urlsplit(link)
    if parts.hostname and parts.hostname.endswith("bing.com") and "apiclick" in parts.path:
        target = parse_qs(parts.query).get("url")
        if target and target[0].startswith(("http://", "https://")):
            return target[0]
    return link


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
                url=unwrap_link(entry.get("link")),
                published_at=published,
                text=(entry.get("summary") or "")[:2000],
            )
        )
    items.sort(key=lambda i: i.published_at or datetime.min.replace(tzinfo=UTC), reverse=True)
    return items
