from datetime import date
from pathlib import Path

import pytest

from helpers import FakeResponse, FakeSession
from radar.http import PoliteFetcher, RobotsDisallowedError
from radar.signals.dedupe import (
    canonicalize_url,
    esg_dedupe_key,
    is_near_duplicate,
    jobs_dedupe_key,
    news_dedupe_key,
    normalize_title,
)
from radar.signals.esg_diff import (
    added_lines,
    content_hash,
    extract_main_text,
    meaningful_additions,
)
from radar.signals.jobs import (
    AdzunaClient,
    AdzunaQuotaError,
    employer_matches,
    hiring_signal_type,
    parse_postings,
    relevant_postings,
)
from radar.signals.news import build_news_url, build_query, parse_feed
from radar.signals.taxonomy import ALL_SIGNAL_TYPES, LLM_SIGNAL_TYPES
from radar.usage import InMemoryUsage

# ------------------------------------------------------------------ dedupe ---------------


def test_canonicalize_url() -> None:
    a = canonicalize_url("HTTPS://Example.COM:443/News/Item/?utm_source=x&b=2&a=1&gclid=z#top")
    assert a == "https://example.com/News/Item?a=1&b=2"
    assert canonicalize_url("http://example.com:8080/x/") == "http://example.com:8080/x"
    assert canonicalize_url("https://example.com/") == "https://example.com"


def test_normalize_title_strips_publisher_and_punctuation() -> None:
    assert (
        normalize_title("Acme opens new campus in Pune! - The Hindu")
        == "acme opens new campus in pune"
    )
    assert (
        normalize_title("  ACME   Opens New Campus in Pune | Mint ")
        == "acme opens new campus in pune"
    )


def test_dedupe_keys_are_deterministic_and_distinct() -> None:
    assert news_dedupe_key(1, "Acme opens campus - ET") == news_dedupe_key(1, "acme opens campus")
    assert news_dedupe_key(1, "x") != news_dedupe_key(2, "x")
    assert esg_dedupe_key(1, "https://a.com/esg/", "h") == esg_dedupe_key(
        1, "https://A.com/esg", "h"
    )
    d = date(2026, 12, 7)
    assert jobs_dedupe_key(1, "hiring_cluster", d) == jobs_dedupe_key(
        1, "hiring_cluster", date(2026, 12, 9)
    )
    assert jobs_dedupe_key(1, "hiring_cluster", d) != jobs_dedupe_key(1, "hiring_single", d)
    assert jobs_dedupe_key(1, "hiring_cluster", d) != jobs_dedupe_key(
        1, "hiring_cluster", date(2026, 12, 14)
    )


def test_near_duplicate() -> None:
    assert is_near_duplicate(
        "Acme opens new Pune campus - ET", ["Acme opens new Pune campus - Mint"]
    )
    assert not is_near_duplicate("Acme opens new Pune campus", ["Acme Q2 results beat estimates"])
    assert not is_near_duplicate("anything", [])


def test_taxonomy() -> None:
    assert "irrelevant" in LLM_SIGNAL_TYPES
    assert "hiring_cluster" in ALL_SIGNAL_TYPES and "hiring_cluster" not in LLM_SIGNAL_TYPES


# ------------------------------------------------------------------ news -----------------

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Acme opens Pune campus - ET</title><link>https://news.example/a</link>
<pubDate>Fri, 04 Dec 2026 10:00:00 GMT</pubDate><description>Acme said...</description></item>
<item><title>Acme releases BRSR - Mint</title><link>https://news.example/b</link>
<pubDate>Sat, 05 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title></title><link>https://news.example/c</link></item>
</channel></rss>"""


def test_parse_feed_sorted_newest_first() -> None:
    items = parse_feed(RSS)
    assert [i.title for i in items] == ["Acme releases BRSR - Mint", "Acme opens Pune campus - ET"]
    assert items[0].published_at is not None and items[0].published_at.tzinfo is not None
    assert items[1].text == "Acme said..."


def test_news_query() -> None:
    q = build_query("Acme Ltd")
    assert q.startswith('"Acme Ltd" (') and '"net zero"' in q
    assert build_news_url("Acme").startswith("https://www.bing.com/news/search?format=rss&q=")
    assert build_news_url("Acme", "google_news").startswith("https://news.google.com/rss/")
    with pytest.raises(ValueError):
        build_news_url("Acme", "yahoo")


def test_unwrap_bing_redirect() -> None:
    from radar.signals.news import unwrap_link

    wrapped = (
        "http://www.bing.com/news/apiclick.aspx?ref=FexRss&aid=&tid=x&"
        "url=https%3a%2f%2fwww.example.com%2fstory%3fid%3d1&c=1"
    )
    assert unwrap_link(wrapped) == "https://www.example.com/story?id=1"
    assert unwrap_link("https://www.example.com/a") == "https://www.example.com/a"
    assert (
        unwrap_link("http://www.bing.com/news/apiclick.aspx?url=javascript:x")
        == "http://www.bing.com/news/apiclick.aspx?url=javascript:x"
    )
    assert unwrap_link(None) is None
    feed = (
        b"<rss><channel><item><title>T</title><link>"
        + wrapped.replace("&", "&amp;").encode()
        + b"</link></item></channel></rss>"
    )
    assert parse_feed(feed)[0].url == "https://www.example.com/story?id=1"


# ------------------------------------------------------------------ esg diff -------------

OLD = """<html><body><nav>Menu</nav><main><h1>Sustainability</h1>
<p>Our ESG approach focuses on people and planet across operations.</p>
<p>Last updated: 1 Jan 2026</p><p>Report archive for FY 2023-24 sustainability report</p></main>
<footer>© 2026 Acme</footer><script>var x=1</script></body></html>"""


def test_extract_main_text_drops_chrome() -> None:
    text = extract_main_text(OLD)
    assert "Menu" not in text and "var x" not in text and "© 2026" not in text
    assert text.splitlines()[0] == "Sustainability"


def test_meaningful_additions_ignores_date_only_and_boilerplate() -> None:
    old = extract_main_text(OLD)
    date_only = extract_main_text(OLD.replace("1 Jan 2026", "3 Dec 2026"))
    assert content_hash(old) != content_hash(date_only)
    assert added_lines(old, date_only) == ["Last updated: 3 Dec 2026"]
    assert meaningful_additions(old, date_only) == []
    new = extract_main_text(
        OLD.replace(
            "</main>",
            "<p>Our Business Responsibility and Sustainability Report FY 2025-26 is now "
            "available, with a new net zero target for 2040.</p></main>",
        )
    )
    adds = meaningful_additions(old, new)
    assert len(adds) == 1 and "net zero target" in adds[0]


def test_short_or_numeric_lines_are_noise() -> None:
    assert meaningful_additions("a", "a\n12,345 | 2026") == []
    assert meaningful_additions("a", "a\nCopyright Acme Industries Limited 2026") == []


# ------------------------------------------------------------------ jobs -----------------

PAYLOAD = {
    "results": [
        {
            "title": "Facility Manager",
            "company": {"display_name": "Acme Realty Ltd"},
            "redirect_url": "https://adzuna/1",
            "created": "2026-12-01T10:00:00Z",
            "location": {"display_name": "Pune"},
        },
        {
            "title": "Energy Manager - Campus",
            "company": {"display_name": "Acme Realty Limited"},
            "redirect_url": "https://adzuna/2",
            "created": "2026-12-02T10:00:00Z",
        },
        {
            "title": "Maintenance Engineer HVAC",
            "company": {"display_name": "ACME REALTY"},
            "created": "bad-date",
        },
        {"title": "Sales Executive", "company": {"display_name": "Acme Realty Ltd"}},
        {"title": "Facility Manager", "company": {"display_name": "Other Corp"}},
    ]
}


def test_parse_and_filter_postings() -> None:
    postings = parse_postings(PAYLOAD)
    assert len(postings) == 5 and postings[2].created is None
    rel = relevant_postings("Acme Realty Limited", postings)
    assert [p.title for p in rel] == [
        "Facility Manager",
        "Energy Manager - Campus",
        "Maintenance Engineer HVAC",
    ]
    assert hiring_signal_type(len(rel)) == "hiring_cluster"
    assert hiring_signal_type(1) == "hiring_single" and hiring_signal_type(0) is None


def test_employer_matches() -> None:
    assert employer_matches("Acme Realty Ltd", "ACME Realty Private Limited")
    assert not employer_matches("Acme Realty Ltd", "Zenith Realty Ltd")
    assert not employer_matches("Acme Realty Ltd", "")


def _adzuna(tmp_path: Path, handler, limit: int = 5) -> tuple[AdzunaClient, InMemoryUsage]:
    usage = InMemoryUsage()
    c = AdzunaClient(
        "id",
        "key",
        usage=usage,
        daily_limit=limit,
        cache_dir=tmp_path,
        user_agent="UA",
        session=FakeSession(handler),  # type: ignore[arg-type]
        today=date(2026, 12, 7),
    )
    return c, usage


def test_adzuna_caches_per_day(tmp_path: Path) -> None:
    calls = []

    def handler(m, u, kw):
        calls.append(kw["params"])
        return FakeResponse(payload=PAYLOAD)

    c, usage = _adzuna(tmp_path, handler)
    assert len(c.search(1, "Acme Realty")) == 5
    assert len(c.search(1, "Acme Realty")) == 5
    assert len(calls) == 1 and calls[0]["company"] == "Acme Realty"
    assert usage.count_today("adzuna") == 1


def test_adzuna_quota_and_errors(tmp_path: Path) -> None:
    c, _ = _adzuna(tmp_path, lambda m, u, k: FakeResponse(payload=PAYLOAD), limit=1)
    c.search(1, "A")
    with pytest.raises(AdzunaQuotaError):
        c.search(2, "B")
    c2, _ = _adzuna(tmp_path / "x", lambda m, u, k: FakeResponse(429))
    with pytest.raises(AdzunaQuotaError):
        c2.search(1, "A")
    c3, _ = _adzuna(tmp_path / "y", lambda m, u, k: FakeResponse(500))
    with pytest.raises(RuntimeError):
        c3.search(1, "A")
    with pytest.raises(AdzunaQuotaError):
        AdzunaClient(
            "", "", usage=InMemoryUsage(), daily_limit=5, cache_dir=tmp_path, user_agent="UA"
        )
    with pytest.raises(AdzunaQuotaError):
        AdzunaClient(
            "i", "k", usage=InMemoryUsage(), daily_limit=0, cache_dir=tmp_path, user_agent="UA"
        )


# ------------------------------------------------------------------ robots / throttle ----


def _fetcher(robots: FakeResponse, page: FakeResponse | None = None):
    t = [0.0]
    sleeps: list[float] = []

    def handler(m, u, kw):
        assert kw["headers"]["User-Agent"] == "RadarBot/1"
        return robots if u.endswith("/robots.txt") else (page or FakeResponse(200, text_body="ok"))

    session = FakeSession(handler)
    f = PoliteFetcher(
        "RadarBot/1",
        min_interval=3.0,
        session=session,  # type: ignore[arg-type]
        clock=lambda: t[0],
        sleep=lambda s: sleeps.append(s),
    )
    return f, session, sleeps


def test_robots_disallow_and_allow() -> None:
    f, _, _ = _fetcher(FakeResponse(200, text_body="User-agent: *\nDisallow: /private\n"))
    assert f.allowed("https://site.test/public/x")
    assert not f.allowed("https://site.test/private/x")
    with pytest.raises(RobotsDisallowedError):
        f.get("https://site.test/private/x")


def test_robots_404_allows_and_5xx_disallows() -> None:
    f, _, _ = _fetcher(FakeResponse(404))
    assert f.allowed("https://site.test/anything")
    f2, _, _ = _fetcher(FakeResponse(503))
    assert not f2.allowed("https://site.test/anything")


def test_throttle_and_crawl_delay() -> None:
    f, session, sleeps = _fetcher(FakeResponse(200, text_body="User-agent: *\nCrawl-delay: 10\n"))
    f.get("https://site.test/a")
    f.get("https://site.test/b")
    assert sleeps and max(sleeps) == 10.0  # crawl-delay beats the 3 s minimum
    assert sum(1 for c in session.calls if c[1].endswith("robots.txt")) == 1  # robots cached
