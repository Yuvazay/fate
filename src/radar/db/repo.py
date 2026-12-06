"""Repository functions. Writes are idempotent upserts on natural keys.

``filings`` and ``extracted_fields`` are never edited by hand. The only pipeline writes to
``extracted_fields`` are (a) the extraction upsert for a (filing, field, prompt_version) and
(b) the ``validated``/``validation_notes`` flags computed from data already stored.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from radar.db.models import (
    Company,
    ExtractedField,
    Filing,
    FitScore,
    Signal,
)
from radar.evidence import EvidenceMap, FieldEvidence, SignalRecord

COMPANY_COLUMNS = (
    "name",
    "ticker",
    "isin",
    "sector",
    "hq_city",
    "hq_state",
    "website",
    "esg_page_url",
)


def upsert_company(s: Session, data: dict[str, Any]) -> Company:
    """Insert or update a company. Matches on ISIN when present, else on exact name."""
    values = {k: (data.get(k) or None) for k in COMPANY_COLUMNS}
    if not values["name"]:
        raise ValueError("company name is required")
    if values["isin"]:
        stmt = insert(Company).values(**values)
        update = {k: stmt.excluded[k] for k in COMPANY_COLUMNS if k != "isin" and values[k]}
        stmt = stmt.on_conflict_do_update(
            index_elements=["isin"], set_=update or {"name": stmt.excluded.name}
        )
        s.execute(stmt)
        company = s.scalars(select(Company).where(Company.isin == values["isin"])).one()
        return company
    existing = s.scalars(select(Company).where(Company.name == values["name"])).first()
    if existing is None:
        existing = Company(**values)
        s.add(existing)
    else:
        for k, v in values.items():
            if v:
                setattr(existing, k, v)
    s.flush()
    return existing


def add_filing(s: Session, **values: Any) -> tuple[Filing, bool]:
    """Insert a filing unless (company, FY, doc_type, file_hash) exists. Returns (row, created)."""
    stmt = (
        insert(Filing)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=["company_id", "fiscal_year", "doc_type", "file_hash"]
        )
        .returning(Filing.id)
    )
    new_id = s.execute(stmt).scalar_one_or_none()
    filing = s.scalars(
        select(Filing).where(
            Filing.company_id == values["company_id"],
            Filing.fiscal_year == values["fiscal_year"],
            Filing.doc_type == values["doc_type"],
            Filing.file_hash == values["file_hash"],
        )
    ).one()
    return filing, new_id is not None


def find_filing(
    s: Session, company_id: int, fiscal_year: str, doc_type: str, source_url: str
) -> Filing | None:
    return s.scalars(
        select(Filing).where(
            Filing.company_id == company_id,
            Filing.fiscal_year == fiscal_year,
            Filing.doc_type == doc_type,
            Filing.source_url == source_url,
        )
    ).first()


def primary_filing(s: Session, company_id: int) -> Filing | None:
    """Most recent BRSR filing, else the most recent document of any type."""
    rows = s.scalars(select(Filing).where(Filing.company_id == company_id)).all()
    if not rows:
        return None
    return sorted(rows, key=lambda f: (f.doc_type == "BRSR", f.fiscal_year, f.id))[-1]


def upsert_extracted(
    s: Session, filing_id: int, ev: FieldEvidence, *, prompt_version: str, model: str
) -> int:
    """Upsert one extracted field on (filing_id, field_name, prompt_version). Returns its id.

    Validation flags are reset because the value may have changed; run validation after.
    """
    values = {
        "filing_id": filing_id,
        "field_name": ev.field_name,
        "value": ev.value,
        "value_numeric": ev.value_numeric,
        "unit": ev.unit,
        "status": ev.status,
        "page": ev.page,
        "quote": ev.quote,
        "confidence": ev.confidence,
        "prompt_version": prompt_version,
        "model": model,
        "validated": False,
        "validation_notes": ev.validation_notes,
    }
    base = insert(ExtractedField).values(**values)
    stmt = base.on_conflict_do_update(
        index_elements=["filing_id", "field_name", "prompt_version"],
        set_={
            k: base.excluded[k]
            for k in values
            if k not in ("filing_id", "field_name", "prompt_version")
        }
        | {"extracted_at": base.excluded.extracted_at},
    ).returning(ExtractedField.id)
    return int(s.execute(stmt).scalar_one())


def to_evidence(row: ExtractedField) -> FieldEvidence:
    return FieldEvidence(
        field_name=row.field_name,
        status=row.status,
        value=row.value,
        value_numeric=Decimal(row.value_numeric) if row.value_numeric is not None else None,
        unit=row.unit,
        page=row.page,
        quote=row.quote,
        validated=bool(row.validated),
        id=row.id,
        confidence=row.confidence,
        validation_notes=row.validation_notes,
    )


def latest_prompt_version(s: Session, filing_id: int) -> str | None:
    row = s.scalars(
        select(ExtractedField)
        .where(ExtractedField.filing_id == filing_id)
        .order_by(ExtractedField.extracted_at.desc(), ExtractedField.id.desc())
    ).first()
    return row.prompt_version if row else None


def load_evidence(s: Session, filing_id: int, prompt_version: str | None = None) -> EvidenceMap:
    """Evidence for one filing and prompt version (default: the most recent version)."""
    version = prompt_version or latest_prompt_version(s, filing_id)
    if version is None:
        return {}
    rows = s.scalars(
        select(ExtractedField).where(
            ExtractedField.filing_id == filing_id, ExtractedField.prompt_version == version
        )
    ).all()
    return {r.field_name: to_evidence(r) for r in rows}


def extracted_rows(s: Session, filing_id: int, prompt_version: str) -> Sequence[ExtractedField]:
    return s.scalars(
        select(ExtractedField).where(
            ExtractedField.filing_id == filing_id, ExtractedField.prompt_version == prompt_version
        )
    ).all()


def latest_fit_score(s: Session, company_id: int) -> FitScore | None:
    return s.scalars(
        select(FitScore)
        .where(FitScore.company_id == company_id)
        .order_by(FitScore.computed_at.desc(), FitScore.id.desc())
    ).first()


def to_signal_record(row: Signal) -> SignalRecord:
    return SignalRecord(
        id=row.id,
        signal_type=row.signal_type,
        llm_confidence=row.llm_confidence,
        published_at=row.published_at,
        detected_at=row.detected_at,
        title=row.title,
        url=row.url,
        summary=row.summary,
        source=row.source,
    )


def company_signals(s: Session, company_id: int) -> list[SignalRecord]:
    rows = s.scalars(select(Signal).where(Signal.company_id == company_id)).all()
    return [to_signal_record(r) for r in rows]


def insert_signal(s: Session, **values: Any) -> int | None:
    """Insert a signal unless its dedupe_key exists. Returns the new id or None (duplicate)."""
    stmt = (
        insert(Signal)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(Signal.id)
    )
    new_id = s.execute(stmt).scalar_one_or_none()
    return int(new_id) if new_id is not None else None
