"""Read-only queries behind the dashboard (CLAUDE.md 12). Timing is recomputed on read."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pymupdf as fitz
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from radar.db.models import Brief, Company, Draft, ExtractedField, Filing, Signal
from radar.db.repo import latest_fit_score, primary_filing, to_signal_record
from radar.pipeline import funnel, latest_priority, ranked_companies
from radar.scoring.config import SECTOR_DISPLAY
from radar.scoring.timing import signal_age_days, signal_timing

STATUS_LABEL = {
    "found": "found",
    "not_found": "not found",
    "not_disclosed": "not disclosed",
    "ambiguous": "ambiguous",
}


def scored_sector(breakdown: dict[str, Any] | None) -> str | None:
    """Sector label the fit score used (from the filing, else the universe list)."""
    for f in (breakdown or {}).get("factors", []):
        if f.get("factor") == "sector":
            label = (f.get("inputs") or {}).get("normalized")
            return SECTOR_DISPLAY.get(label, label) if label else None
    return None


def funnel_rows(s: Session) -> list[dict[str, Any]]:
    f = funnel(s)
    rows, prev = [], None
    for stage, n in f.items():
        rows.append(
            {
                "stage": stage,
                "count": n,
                "conversion_from_previous": (f"{100 * n / prev:.0f}%" if prev else "—"),
            }
        )
        prev = n
    return rows


def ranked_rows(s: Session, now: datetime, limit: int = 25) -> list[dict[str, Any]]:
    out = []
    for company, fit in ranked_companies(s)[:limit]:
        prio = latest_priority(s, company.id)
        last = None
        if prio is not None and prio.top_signal_id is not None:
            sig = s.get(Signal, prio.top_signal_id)
            if sig is not None:
                last = f"{sig.signal_type}: {sig.title or ''}"[:120]
        out.append(
            {
                "company_id": company.id,
                "company": company.name,
                "sector": scored_sector(fit.breakdown) or company.sector or "not found",
                "fit_score": fit.fit_score,
                "tier": fit.tier,
                "priority": prio.priority if prio else "not computed",
                "timing_at_last_run": prio.timing_score if prio else None,
                "last_signal": last or "none",
                "reason": fit.reason,
            }
        )
    return out


def evidence_rows(s: Session, company_id: int) -> tuple[Filing | None, list[dict[str, Any]]]:
    filing = primary_filing(s, company_id)
    if filing is None:
        return None, []
    rows = s.scalars(
        select(ExtractedField)
        .where(ExtractedField.filing_id == filing.id)
        .order_by(ExtractedField.prompt_version.desc(), ExtractedField.field_name)
    ).all()
    latest_version = rows[0].prompt_version if rows else None
    out = []
    for r in rows:
        if r.prompt_version != latest_version:
            continue
        out.append(
            {
                "id": r.id,
                "field": r.field_name,
                "status": STATUS_LABEL.get(r.status, r.status),
                "value": r.value if r.value is not None else STATUS_LABEL.get(r.status, r.status),
                "normalized": (
                    f"{r.value_numeric} {r.unit or ''}".strip()
                    if r.value_numeric is not None
                    else ""
                ),
                "page": r.page,
                "quote": r.quote or "",
                "confidence": float(r.confidence) if r.confidence is not None else None,
                "validated": (
                    "yes" if r.validated else ("WARNING: no" if r.status == "found" else "n/a")
                ),
                "validation_notes": r.validation_notes or "",
                "prompt_version": r.prompt_version,
                "model": r.model,
            }
        )
    return filing, out


def fit_detail(s: Session, company_id: int) -> dict[str, Any] | None:
    fit = latest_fit_score(s, company_id)
    if fit is None:
        return None
    return {
        "score": fit.fit_score,
        "tier": fit.tier,
        "reason": fit.reason,
        "version": fit.scoring_version,
        "factors": fit.breakdown.get("factors", []),
    }


def render_page_png(pdf_path: str, page: int, zoom: float = 1.5) -> bytes | None:
    """PNG of one 1-based PDF page, or None if the file/page is unavailable."""
    path = Path(pdf_path)
    if not path.exists():
        return None
    with fitz.open(path) as doc:
        if not 1 <= page <= doc.page_count:
            return None
        pix = doc[page - 1].get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        return bytes(pix.tobytes("png"))


@dataclass
class SignalRow:
    id: int
    company: str
    signal_type: str
    title: str
    url: str | None
    source: str | None
    age_days: float
    timing_now: int
    confidence: float | None
    summary: str


def signal_rows(s: Session, now: datetime, include_irrelevant: bool = False) -> list[SignalRow]:
    rows = s.execute(
        select(Signal, Company.name).join(Company, Company.id == Signal.company_id)
    ).all()
    out = []
    for sig, name in rows:
        if sig.signal_type == "irrelevant" and not include_irrelevant:
            continue
        rec = to_signal_record(sig)
        out.append(
            SignalRow(
                id=sig.id,
                company=name,
                signal_type=sig.signal_type,
                title=sig.title or "",
                url=sig.url,
                source=sig.source,
                age_days=round(signal_age_days(rec, now), 1),
                timing_now=signal_timing(rec, now),
                confidence=float(sig.llm_confidence) if sig.llm_confidence is not None else None,
                summary=sig.summary or "",
            )
        )
    out.sort(key=lambda r: (r.age_days, -r.timing_now))
    return out


def drafts_for_review(s: Session) -> list[tuple[Draft, Brief, Company]]:
    rows = s.execute(
        select(Draft, Brief, Company)
        .join(Brief, Draft.brief_id == Brief.id)
        .join(Company, Company.id == Brief.company_id)
        .order_by(Draft.id.desc())
    ).all()
    return [(d, b, c) for d, b, c in rows]


def eval_accuracy_rows(s: Session) -> list[dict[str, Any]]:
    rows = (
        s.execute(
            text(
                "select prompt_version, field_name, n_labels, status_accuracy, value_accuracy, "
                "page_accuracy from eval_accuracy order by field_name, prompt_version"
            )
        )
        .mappings()
        .all()
    )

    def pct(v: Any) -> str:
        return "n/a" if v is None else f"{100 * float(v):.1f}%"

    return [
        {
            "prompt_version": r["prompt_version"],
            "field": r["field_name"],
            "labels": r["n_labels"],
            "status": pct(r["status_accuracy"]),
            "value": pct(r["value_accuracy"]),
            "page": pct(r["page_accuracy"]),
        }
        for r in rows
    ]
