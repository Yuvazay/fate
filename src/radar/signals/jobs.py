"""Adzuna jobs signal (CLAUDE.md 10.3). Top-25 accounts only; results cached per day.

Relevance is decided by deterministic title rules (no LLM call), and the signal type by the
count of relevant openings: a cluster (>= HIRING_CLUSTER_MIN) is a stronger signal than a
single posting. Confidence for rule-assigned types is 1.0 (documented in the taxonomy).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import requests

from radar.usage import DailyQuota, UsageTracker

ADZUNA_URL = "https://api.adzuna.com/v1/api/jobs/in/search/1"
ROLE_QUERY = "facility facilities maintenance energy sustainability"
RELEVANT_TITLE_RE = re.compile(
    r"\b(facilit(y|ies)|maintenance|energy|sustainability|esg|hvac|mep|utilities|"
    r"building services|estate manager|property manager)\b",
    re.IGNORECASE,
)
HIRING_CLUSTER_MIN = 3


class AdzunaQuotaError(RuntimeError):
    """Daily Adzuna ceiling reached (or not configured)."""


@dataclass(frozen=True)
class Posting:
    title: str
    company: str
    url: str | None
    created: datetime | None
    location: str | None


def parse_postings(payload: dict[str, Any]) -> list[Posting]:
    out: list[Posting] = []
    for r in payload.get("results", []):
        created = None
        if r.get("created"):
            try:
                created = datetime.fromisoformat(str(r["created"]).replace("Z", "+00:00"))
            except ValueError:
                created = None
        out.append(
            Posting(
                title=str(r.get("title") or "").strip(),
                company=str((r.get("company") or {}).get("display_name") or "").strip(),
                url=r.get("redirect_url"),
                created=created,
                location=(r.get("location") or {}).get("display_name"),
            )
        )
    return out


def _norm(name: str) -> str:
    name = name.lower()
    name = re.sub(r"\b(limited|ltd|pvt|private|inc|plc|co|company)\b\.?", " ", name)
    return re.sub(r"[^a-z0-9]+", " ", name).strip()


def employer_matches(company_name: str, employer: str) -> bool:
    """Guard against name clashes: the employer must contain the company's core name."""
    core, emp = _norm(company_name), _norm(employer)
    return bool(core) and (core in emp or emp in core) and len(emp) >= 3


def relevant_postings(company_name: str, postings: list[Posting]) -> list[Posting]:
    return [
        p
        for p in postings
        if employer_matches(company_name, p.company) and RELEVANT_TITLE_RE.search(p.title)
    ]


def hiring_signal_type(count: int) -> str | None:
    if count >= HIRING_CLUSTER_MIN:
        return "hiring_cluster"
    if count >= 1:
        return "hiring_single"
    return None


class AdzunaClient:
    """Free-tier Adzuna search with a daily ceiling and a per-day on-disk cache."""

    def __init__(
        self,
        app_id: str,
        app_key: str,
        *,
        usage: UsageTracker,
        daily_limit: int,
        cache_dir: Path,
        user_agent: str,
        session: requests.Session | None = None,
        today: date | None = None,
    ) -> None:
        if not app_id or not app_key:
            raise AdzunaQuotaError("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set")
        if daily_limit <= 0:
            raise AdzunaQuotaError(
                "ADZUNA_DAILY_REQUEST_LIMIT not configured; set it from docs/quotas.md"
            )
        self._id, self._key = app_id, app_key
        self.usage = usage
        self.quota = DailyQuota("adzuna", daily_limit, usage)
        self.cache_dir = cache_dir
        self.user_agent = user_agent
        self.session = session or requests.Session()
        self.today = today or datetime.now(UTC).date()

    def _cache_path(self, company_id: int) -> Path:
        return self.cache_dir / "adzuna" / self.today.isoformat() / f"{company_id}.json"

    def search(self, company_id: int, company_name: str) -> list[Posting]:
        """Return postings for the company (cached for the day). Raises AdzunaQuotaError."""
        path = self._cache_path(company_id)
        if path.exists():
            return parse_postings(json.loads(path.read_text(encoding="utf-8")))
        if self.quota.exhausted():
            self.usage.record("adzuna", status="blocked_quota", endpoint="search")
            raise AdzunaQuotaError("daily Adzuna ceiling reached; stopping until tomorrow")
        params = {
            "app_id": self._id,
            "app_key": self._key,
            "results_per_page": "50",
            "what_or": ROLE_QUERY,
            "company": company_name,
            "max_days_old": "30",
            "content-type": "application/json",
        }
        try:
            resp = self.session.get(
                ADZUNA_URL, params=params, timeout=60, headers={"User-Agent": self.user_agent}
            )
        except requests.RequestException as exc:
            self.usage.record("adzuna", status="error", endpoint="search")
            raise RuntimeError(f"Adzuna request failed: {type(exc).__name__}") from exc
        status = (
            "ok"
            if resp.status_code == 200
            else ("rate_limited" if resp.status_code == 429 else "error")
        )
        self.usage.record("adzuna", status=status, endpoint="search")
        if resp.status_code == 429:
            raise AdzunaQuotaError("Adzuna returned 429; stopping (no retry loop)")
        if resp.status_code != 200:
            raise RuntimeError(f"Adzuna HTTP {resp.status_code}")
        payload = resp.json()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        return parse_postings(payload)
