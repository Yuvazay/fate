"""Deterministic dedupe keys, URL canonicalization and near-duplicate titles. Pure."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {
    "gclid",
    "fbclid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "ref",
    "ref_src",
    "cmpid",
    "ocid",
    "_ga",
    "yclid",
    "msclkid",
    "si",
}
NEAR_DUPLICATE_RATIO = 0.9


def canonicalize_url(url: str) -> str:
    """Lowercase scheme/host, drop fragment, tracking params (utm_* etc.), default ports,
    and a trailing slash; sort the remaining query parameters."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    netloc = (
        host
        if port is None or (scheme, port) in (("http", 80), ("https", 443))
        else f"{host}:{port}"
    )
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    )
    path = parts.path.rstrip("/") or ""
    return urlunsplit((scheme, netloc, path, urlencode(query), ""))


def normalize_title(title: str) -> str:
    """Lowercase, strip a trailing " - Publisher" (Google News), punctuation and spacing."""
    t = unicodedata.normalize("NFKC", title).strip()
    t = re.sub(r"\s+[-–—|]\s+[^-–—|]{1,60}$", "", t)
    t = t.lower()
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _h(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def news_dedupe_key(company_id: int, title: str) -> str:
    """CLAUDE.md 10.1: hash(company_id + normalized_title)."""
    return "news:" + _h(company_id, normalize_title(title))


def esg_dedupe_key(company_id: int, url: str, content_hash: str) -> str:
    return "esg:" + _h(company_id, canonicalize_url(url), content_hash)


def jobs_dedupe_key(company_id: int, signal_type: str, on: date) -> str:
    """One hiring signal per company, type and ISO week."""
    year, week, _ = on.isocalendar()
    return "jobs:" + _h(company_id, signal_type, f"{year}-W{week:02d}")


def is_near_duplicate(title: str, others: list[str], ratio: float = NEAR_DUPLICATE_RATIO) -> bool:
    """True if ``title`` is at least ``ratio`` similar to any title in ``others``."""
    a = normalize_title(title)
    return any(SequenceMatcher(None, a, normalize_title(o)).ratio() >= ratio for o in others)
