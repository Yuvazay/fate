"""SQLAlchemy 2 models. Schema follows CLAUDE.md section 6; change it only via Alembic.

Extra columns beyond CLAUDE.md (documented in docs/schema_notes.md):
- ``eval_labels.true_unit``, ``true_pages`` (table spread), ``prev_year_value`` and ``notes``
  so the eval harness can classify ``wrong_year`` misses and accept a page spread.
- ``esg_snapshots`` table, because CLAUDE.md 10.2 says ESG page snapshots live in the DB.
- ``drafts.validation_status`` / ``validation_errors`` so a failed draft is surfaced, not hidden.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

FIELD_STATUSES = ("found", "not_disclosed", "not_found", "ambiguous")
DRAFT_STATUSES = ("pending_review", "approved", "rejected")
PRIORITIES = ("act_now", "nurture", "ignore")
TIERS = ("A", "B", "C")
DOC_TYPES = ("BRSR", "ANNUAL_REPORT", "SUSTAINABILITY_REPORT")


def _in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


class Base(DeclarativeBase):
    pass


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    ticker: Mapped[str | None] = mapped_column(Text)
    isin: Mapped[str | None] = mapped_column(Text, unique=True)
    sector: Mapped[str | None] = mapped_column(Text)
    hq_city: Mapped[str | None] = mapped_column(Text)
    hq_state: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(Text)
    esg_page_url: Mapped[str | None] = mapped_column(Text)
    hubspot_company_id: Mapped[str | None] = mapped_column(Text)
    in_top25: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Filing(Base):
    __tablename__ = "filings"
    __table_args__ = (
        UniqueConstraint("company_id", "fiscal_year", "doc_type", "file_hash"),
        CheckConstraint(_in("doc_type", DOC_TYPES), name="ck_filings_doc_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"), nullable=False)
    fiscal_year: Mapped[str] = mapped_column(Text, nullable=False)
    doc_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_hash: Mapped[str] = mapped_column(Text, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    has_text_layer: Mapped[bool | None] = mapped_column(Boolean)
    downloaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ExtractedField(Base):
    __tablename__ = "extracted_fields"
    __table_args__ = (
        UniqueConstraint("filing_id", "field_name", "prompt_version"),
        CheckConstraint(_in("status", FIELD_STATUSES), name="ck_extracted_fields_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    filing_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("filings.id"), nullable=False)
    field_name: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str | None] = mapped_column(Text)
    value_numeric: Mapped[Decimal | None] = mapped_column(Numeric)
    unit: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    validated: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    validation_notes: Mapped[str | None] = mapped_column(Text)
    extracted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FitScore(Base):
    __tablename__ = "fit_scores"
    __table_args__ = (
        CheckConstraint("fit_score BETWEEN 0 AND 100", name="ck_fit_scores_range"),
        CheckConstraint(_in("tier", TIERS), name="ck_fit_scores_tier"),
        Index("ix_fit_scores_company_computed", "company_id", "computed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"), nullable=False)
    filing_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("filings.id"))
    fit_score: Mapped[int] = mapped_column(Integer, nullable=False)
    tier: Mapped[str] = mapped_column(Text, nullable=False)
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    scoring_version: Mapped[str] = mapped_column(Text, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (Index("ix_signals_company", "company_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"), nullable=False)
    signal_type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    llm_confidence: Mapped[Decimal | None] = mapped_column(Numeric)
    summary: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    timing_score: Mapped[int | None] = mapped_column(Integer)


class PriorityScore(Base):
    __tablename__ = "priority_scores"
    __table_args__ = (
        CheckConstraint(_in("priority", PRIORITIES), name="ck_priority_scores_priority"),
        Index("ix_priority_scores_company_computed", "company_id", "computed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"), nullable=False)
    fit_score_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("fit_scores.id"))
    timing_score: Mapped[int | None] = mapped_column(Integer)
    priority: Mapped[str] = mapped_column(Text, nullable=False)
    top_signal_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("signals.id"))
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Brief(Base):
    __tablename__ = "briefs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"), nullable=False)
    signal_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("signals.id"))
    snapshot: Mapped[Any | None] = mapped_column(JSONB)
    pain_points: Mapped[Any | None] = mapped_column(JSONB)
    matched_modules: Mapped[Any | None] = mapped_column(JSONB)
    opening_line: Mapped[str | None] = mapped_column(Text)
    discovery_questions: Mapped[Any | None] = mapped_column(JSONB)
    case_study: Mapped[Any | None] = mapped_column(JSONB)
    evidence_refs: Mapped[Any | None] = mapped_column(JSONB)
    validation_status: Mapped[str | None] = mapped_column(Text)
    validation_errors: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Draft(Base):
    __tablename__ = "drafts"
    __table_args__ = (CheckConstraint(_in("status", DRAFT_STATUSES), name="ck_drafts_status"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    brief_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("briefs.id"), nullable=False)
    subject: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    word_count: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        Text, server_default=text("'pending_review'"), nullable=False
    )
    reviewer_note: Mapped[str | None] = mapped_column(Text)
    hubspot_task_id: Mapped[str | None] = mapped_column(Text)
    validation_status: Mapped[str | None] = mapped_column(Text)
    validation_errors: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EvalLabel(Base):
    __tablename__ = "eval_labels"
    __table_args__ = (
        UniqueConstraint("filing_id", "field_name"),
        CheckConstraint(_in("true_status", ("found", "not_disclosed")), name="ck_eval_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    filing_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("filings.id"), nullable=False)
    field_name: Mapped[str] = mapped_column(Text, nullable=False)
    true_value: Mapped[str | None] = mapped_column(Text)
    true_numeric: Mapped[Decimal | None] = mapped_column(Numeric)
    true_unit: Mapped[str | None] = mapped_column(Text)
    true_status: Mapped[str] = mapped_column(Text, nullable=False)
    true_page: Mapped[int | None] = mapped_column(Integer)
    true_pages: Mapped[Any | None] = mapped_column(JSONB)
    prev_year_value: Mapped[Decimal | None] = mapped_column(Numeric)
    notes: Mapped[str | None] = mapped_column(Text)
    labelled_by: Mapped[str | None] = mapped_column(Text)
    labelled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    command: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)  # running|success|failed|stopped
    dry_run: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    params: Mapped[Any | None] = mapped_column(JSONB)
    summary: Mapped[Any | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiUsage(Base):
    __tablename__ = "api_usage"
    __table_args__ = (Index("ix_api_usage_provider_created", "provider", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str | None] = mapped_column(Text)
    endpoint: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)  # ok|error|rate_limited|...
    requests: Mapped[int] = mapped_column(Integer, server_default=text("1"), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EsgSnapshot(Base):
    __tablename__ = "esg_snapshots"
    __table_args__ = (Index("ix_esg_snapshots_company_url", "company_id", "url", "fetched_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id"), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
