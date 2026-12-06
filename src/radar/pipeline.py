"""Pipeline services used by the CLI and the dashboard. I/O lives here; rules live in the pure
packages (extract.validation, scoring, briefs.validation)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from radar.briefs.context import BriefContext, build_context
from radar.briefs.generator import (
    BRIEF_PROMPT_VERSION,
    DRAFT_PROMPT_VERSION,
    BriefProse,
    generate_brief_prose,
    generate_draft,
    load_template,
    render_brief_markdown,
)
from radar.briefs.validation import draft_body_words
from radar.briefs.value_props import ValueProps
from radar.db.models import (
    Brief,
    Company,
    Draft,
    ExtractedField,
    Filing,
    FitScore,
    PriorityScore,
    Signal,
)
from radar.db.repo import (
    company_signals,
    latest_fit_score,
    load_evidence,
    primary_filing,
    to_signal_record,
    upsert_extracted,
)
from radar.evidence import FieldEvidence
from radar.extract.extractor import extract_group, load_prompt
from radar.extract.fields import GROUPS
from radar.extract.validation import validate_all
from radar.llm.base import QuotaExceededError
from radar.llm.client import LLMClient
from radar.parse.pdf import cache_is_current, extract_pages, load_cache, page_texts, write_cache
from radar.scoring.config import SCORING_VERSION
from radar.scoring.fit import compute_fit
from radar.scoring.priority import priority_for
from radar.scoring.timing import account_timing

log = logging.getLogger(__name__)

TOP_N = 25


class PipelineError(RuntimeError):
    """A precondition is not met (e.g. value props not approved); nothing was written."""


# ---------------------------------------------------------------- parse ------------------


@dataclass
class ParseSummary:
    parsed: int = 0
    cached: int = 0
    pages: int = 0
    ocr_pages: int = 0
    ocr_failed_pages: int = 0
    failed: list[str] = field(default_factory=list)


def parse_filings(
    s: Session,
    filings: list[Filing],
    cache_root: Path,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> ParseSummary:
    summary = ParseSummary()
    for f in filings:
        if not force and cache_is_current(cache_root, f.id, f.file_hash):
            summary.cached += 1
            continue
        if dry_run:
            summary.parsed += 1
            continue
        try:
            pages = extract_pages(Path(f.file_path))
        except Exception as exc:  # corrupt PDFs raise various fitz errors
            summary.failed.append(f"filing {f.id}: {type(exc).__name__}: {exc}")
            continue
        write_cache(cache_root, f.id, f.file_hash, pages)
        summary.parsed += 1
        summary.pages += len(pages)
        summary.ocr_pages += sum(p.ocr for p in pages)
        summary.ocr_failed_pages += sum(p.ocr_failed for p in pages)
    return summary


# ---------------------------------------------------------------- extract ----------------


@dataclass
class ExtractSummary:
    filings: int = 0
    groups_called: int = 0
    groups_no_pages: int = 0
    fields_written: int = 0
    planned_calls: int = 0
    not_parsed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    stopped_reason: str | None = None


def extract_filings(
    s: Session,
    filings: list[Filing],
    *,
    llm: LLMClient | None,
    prompts_dir: Path,
    prompt_version: str,
    cache_root: Path,
    groups: tuple[str, ...] = GROUPS,
    dry_run: bool = False,
) -> ExtractSummary:
    """Extract each field group of each filing, upserting rows tagged with prompt_version.

    A group's rows are committed as soon as the group finishes, so a quota stop keeps all
    progress; the next run resumes (cached answers cost nothing).
    """
    summary = ExtractSummary()
    templates = {g: load_prompt(prompts_dir, g, prompt_version) for g in groups}
    model = llm.default_model if llm else "dry-run"
    for f in filings:
        pages = load_cache(cache_root, f.id)
        if not pages:
            summary.not_parsed.append(f"filing {f.id}: run `radar parse` first")
            continue
        summary.filings += 1
        for g in groups:
            try:
                result = extract_group(
                    group=g,
                    pages=pages,
                    llm=llm,
                    template=templates[g],
                    prompt_version=prompt_version,
                    file_hash=f.file_hash,
                    fiscal_year=f.fiscal_year,
                    dry_run=dry_run,
                )
            except QuotaExceededError as exc:
                summary.stopped_reason = str(exc)
                return summary
            except Exception as exc:  # e.g. InvalidLLMOutputError: record and continue
                summary.failed.append(f"filing {f.id} group {g}: {type(exc).__name__}: {exc}")
                continue
            if not result.pages_sent:
                summary.groups_no_pages += 1
            elif dry_run:
                summary.planned_calls += 1
            else:
                summary.groups_called += 1
            if dry_run:
                continue
            for ev in result.fields:
                upsert_extracted(
                    s,
                    f.id,
                    ev,
                    prompt_version=prompt_version,
                    model=model if result.llm_called else "rules",
                )
                summary.fields_written += 1
            s.commit()
    return summary


# ---------------------------------------------------------------- validate ---------------


@dataclass
class ValidateSummary:
    filings: int = 0
    validated: int = 0
    unvalidated_found: int = 0
    not_found: int = 0


def validate_filing(
    s: Session,
    filing: Filing,
    cache_root: Path,
    prompt_version: str | None,
    *,
    dry_run: bool = False,
) -> dict[str, FieldEvidence]:
    evidence = load_evidence(s, filing.id, prompt_version)
    if not evidence:
        return {}
    texts = page_texts(load_cache(cache_root, filing.id))
    result = validate_all(evidence, texts)
    if not dry_run:
        for ev in result.values():
            # Computed flags only (a backfill from stored data), never a value edit.
            s.execute(
                update(ExtractedField)
                .where(ExtractedField.id == ev.id)
                .values(validated=ev.validated, validation_notes=ev.validation_notes)
            )
    return result


def validate_filings(
    s: Session,
    filings: list[Filing],
    cache_root: Path,
    prompt_version: str | None,
    *,
    dry_run: bool = False,
) -> ValidateSummary:
    summary = ValidateSummary()
    for f in filings:
        res = validate_filing(s, f, cache_root, prompt_version, dry_run=dry_run)
        if not res:
            continue
        summary.filings += 1
        for ev in res.values():
            if ev.validated:
                summary.validated += 1
            elif ev.found:
                summary.unvalidated_found += 1
            else:
                summary.not_found += 1
    return summary


# ---------------------------------------------------------------- fit scores -------------


@dataclass
class ScoreSummary:
    scored: int = 0
    unchanged: int = 0
    no_evidence: list[str] = field(default_factory=list)
    tiers: dict[str, int] = field(default_factory=dict)
    top25: list[str] = field(default_factory=list)


def score_fit_all(s: Session, companies: list[Company], *, dry_run: bool = False) -> ScoreSummary:
    """Score each company's primary filing. A new row is written only when the result differs
    from the latest stored score for the same version and filing (idempotent)."""
    summary = ScoreSummary()
    for c in companies:
        filing = primary_filing(s, c.id)
        evidence = load_evidence(s, filing.id) if filing else {}
        if filing is None or not evidence:
            summary.no_evidence.append(c.name)
            continue
        result = compute_fit(evidence, universe_sector=c.sector)
        summary.tiers[result.tier] = summary.tiers.get(result.tier, 0) + 1
        latest = latest_fit_score(s, c.id)
        breakdown = result.breakdown_json()
        if (
            latest is not None
            and latest.scoring_version == result.scoring_version
            and latest.filing_id == filing.id
            and latest.breakdown == breakdown
            and latest.reason == result.reason
        ):
            summary.unchanged += 1
            continue
        if not dry_run:
            s.add(
                FitScore(
                    company_id=c.id,
                    filing_id=filing.id,
                    fit_score=result.score,
                    tier=result.tier,
                    breakdown=breakdown,
                    reason=result.reason,
                    scoring_version=result.scoring_version,
                )
            )
        summary.scored += 1
    if not dry_run:
        s.flush()
        summary.top25 = mark_top25(s)
    return summary


def ranked_companies(s: Session) -> list[tuple[Company, FitScore]]:
    """Companies with their latest fit score under the current scoring version, best first."""
    out: list[tuple[Company, FitScore]] = []
    for c in s.scalars(select(Company)).all():
        fit = latest_fit_score(s, c.id)
        if fit is not None and fit.scoring_version == SCORING_VERSION:
            out.append((c, fit))
    out.sort(key=lambda cf: (-cf[1].fit_score, cf[0].name))
    return out


def mark_top25(s: Session, n: int = TOP_N) -> list[str]:
    ranked = ranked_companies(s)
    top_ids = {c.id for c, _ in ranked[:n]}
    for c in s.scalars(select(Company)).all():
        c.in_top25 = c.id in top_ids
    s.flush()
    return [c.name for c, _ in ranked[:n]]


# ---------------------------------------------------------------- priority ---------------


@dataclass
class PrioritySummary:
    computed: int = 0
    unchanged: int = 0
    by_priority: dict[str, int] = field(default_factory=dict)
    unscored: list[str] = field(default_factory=list)


def score_priority_all(
    s: Session, companies: list[Company], now: datetime, *, dry_run: bool = False
) -> PrioritySummary:
    summary = PrioritySummary()
    for c in companies:
        fit = latest_fit_score(s, c.id)
        if fit is None:
            summary.unscored.append(c.name)
            continue
        timing = account_timing(company_signals(s, c.id), now)
        prio = priority_for(fit.tier, fit.fit_score, timing.score)
        summary.by_priority[prio] = summary.by_priority.get(prio, 0) + 1
        latest = s.scalars(
            select(PriorityScore)
            .where(PriorityScore.company_id == c.id)
            .order_by(PriorityScore.computed_at.desc(), PriorityScore.id.desc())
        ).first()
        if (
            latest is not None
            and latest.fit_score_id == fit.id
            and latest.priority == prio
            and latest.timing_score == timing.score
            and latest.top_signal_id == timing.top_signal_id
        ):
            summary.unchanged += 1
            continue
        if not dry_run:
            s.add(
                PriorityScore(
                    company_id=c.id,
                    fit_score_id=fit.id,
                    timing_score=timing.score,
                    priority=prio,
                    top_signal_id=timing.top_signal_id,
                )
            )
        summary.computed += 1
    s.flush()
    return summary


def latest_priority(s: Session, company_id: int) -> PriorityScore | None:
    return s.scalars(
        select(PriorityScore)
        .where(PriorityScore.company_id == company_id)
        .order_by(PriorityScore.computed_at.desc(), PriorityScore.id.desc())
    ).first()


# ---------------------------------------------------------------- briefs & drafts --------


def brief_context_for(
    s: Session, company: Company, signal: Signal | None, value_props: ValueProps
) -> BriefContext:
    filing = primary_filing(s, company.id)
    if filing is None:
        raise PipelineError(f"{company.name}: no filing")
    evidence = load_evidence(s, filing.id)
    if not evidence:
        raise PipelineError(f"{company.name}: no extracted evidence")
    return build_context(
        company_name=company.name,
        fiscal_year=filing.fiscal_year,
        filing_url=filing.source_url,
        evidence=evidence,
        signal=to_signal_record(signal) if signal is not None else None,
        value_props=value_props,
        universe_sector=company.sector,
    )


def _require_approved(value_props: ValueProps) -> None:
    if not value_props.approved:
        raise PipelineError(
            "docs/facilio_value_props.md is not approved (approved_by/approved_on empty). "
            "Briefs and drafts may only use approved Facilio claims (CLAUDE.md rule 6)."
        )


def generate_brief_for(
    s: Session,
    company: Company,
    *,
    llm: LLMClient | None,
    value_props: ValueProps,
    prompts_dir: Path,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate and store a brief for an act_now company's top signal. Idempotent: returns the
    existing passed brief for the same (company, signal)."""
    _require_approved(value_props)
    prio = latest_priority(s, company.id)
    if (prio is None or prio.priority != "act_now") and not force:
        raise PipelineError(
            f"{company.name}: priority is "
            f"{prio.priority if prio else 'not computed'}, not act_now"
        )
    signal = s.get(Signal, prio.top_signal_id) if prio and prio.top_signal_id else None
    existing = s.scalars(
        select(Brief).where(
            Brief.company_id == company.id,
            Brief.signal_id == (signal.id if signal else None),
            Brief.validation_status == "passed",
        )
    ).first()
    if existing is not None:
        return {"brief_id": existing.id, "status": "exists"}
    ctx = brief_context_for(s, company, signal, value_props)
    if dry_run or llm is None:
        return {
            "brief_id": None,
            "status": "dry_run",
            "pain_points": [p.need for p in ctx.pain_points],
            "modules": [m.name for m in ctx.modules],
        }
    outcome = generate_brief_prose(
        llm, ctx, load_template(prompts_dir, "brief", BRIEF_PROMPT_VERSION)
    )
    prose = outcome.result
    brief = Brief(
        company_id=company.id,
        signal_id=signal.id if signal else None,
        snapshot=[f.to_json() for f in ctx.snapshot],
        pain_points=[p.to_json() for p in ctx.pain_points],
        matched_modules=[m.name for m in ctx.modules],
        opening_line=prose.opening_line if prose else None,
        discovery_questions=prose.discovery_questions if prose else None,
        case_study=(
            {"title": ctx.case_study.title, "url": ctx.case_study.url, "text": ctx.case_study.text}
            if ctx.case_study
            else None
        ),
        evidence_refs=ctx.evidence_ids,
        validation_status="passed" if outcome.passed else "failed",
        validation_errors=outcome.errors or None,
    )
    s.add(brief)
    s.flush()
    return {
        "brief_id": brief.id,
        "status": brief.validation_status,
        "errors": outcome.errors,
        "attempts": outcome.attempts,
    }


def generate_draft_for(
    s: Session,
    brief: Brief,
    *,
    llm: LLMClient | None,
    value_props: ValueProps,
    prompts_dir: Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    _require_approved(value_props)
    if brief.validation_status != "passed":
        raise PipelineError(f"brief {brief.id} did not pass validation; fix it first")
    existing = s.scalars(
        select(Draft).where(
            Draft.brief_id == brief.id,
            Draft.validation_status == "passed",
            Draft.status != "rejected",
        )
    ).first()
    if existing is not None:
        return {"draft_id": existing.id, "status": "exists"}
    company = s.get(Company, brief.company_id)
    assert company is not None
    signal = s.get(Signal, brief.signal_id) if brief.signal_id else None
    ctx = brief_context_for(s, company, signal, value_props)
    if dry_run or llm is None:
        return {"draft_id": None, "status": "dry_run"}
    prose = BriefProse(
        opening_line=brief.opening_line or "",
        discovery_questions=list(brief.discovery_questions or []),
    )
    outcome = generate_draft(
        llm, ctx, prose, load_template(prompts_dir, "draft", DRAFT_PROMPT_VERSION)
    )
    d = outcome.result
    draft = Draft(
        brief_id=brief.id,
        subject=d.subject if d else None,
        body=d.body if d else None,
        word_count=draft_body_words(d.body) if d else None,
        status="pending_review",
        validation_status="passed" if outcome.passed else "failed",
        validation_errors=outcome.errors or None,
    )
    s.add(draft)
    s.flush()
    return {
        "draft_id": draft.id,
        "status": draft.validation_status,
        "errors": outcome.errors,
        "attempts": outcome.attempts,
    }


def case_study_line(title: str, text: str, url: str) -> str:
    """'title: summary (url)', or 'title (url)' when the summary is just the title."""
    if not text or text.strip() == title.strip():
        return f"{title} ({url})"
    return f"{title}: {text} ({url})"


def brief_markdown_from_row(s: Session, brief: Brief) -> str:
    """Render a stored brief (used for HubSpot task bodies and the dashboard)."""
    company = s.get(Company, brief.company_id)
    signal = s.get(Signal, brief.signal_id) if brief.signal_id else None
    name = company.name if company else f"company {brief.company_id}"
    lines = [f"# {name} — sales brief", "", "## Snapshot"]
    for f in brief.snapshot or []:
        pages = ", ".join(f"p.{p}" for p in f.get("pages", []))
        flag = "" if f.get("validated") else " [unvalidated]"
        lines.append(f"- {f['text']}" + (f" ({pages})" if pages else "") + flag)
    lines += ["", "## Likely pain points"]
    lines += [f"- {p['text']}" for p in brief.pain_points or []] or ["- None identified."]
    lines += ["", "## Fitting Facilio modules"]
    lines += [f"- {m}" for m in brief.matched_modules or []] or ["- None approved."]
    if signal is not None:
        lines += [
            "",
            "## Live signal",
            f"- {signal.signal_type}: {signal.title} " f"({signal.url or 'no URL'})",
        ]
    if brief.opening_line:
        lines += ["", "## Opening line", brief.opening_line]
    if brief.discovery_questions:
        lines += ["", "## Discovery questions"]
        lines += [f"{i}. {q}" for i, q in enumerate(brief.discovery_questions, 1)]
    if brief.case_study:
        cs = brief.case_study
        lines += [
            "",
            "## Relevant case study",
            f"- {case_study_line(cs['title'], cs['text'], cs['url'])}",
        ]
    return "\n".join(lines)


# ---------------------------------------------------------------- review & funnel --------


def review_draft(
    s: Session,
    draft_id: int,
    decision: str,
    note: str | None,
    now: datetime,
    *,
    body: str | None = None,
    subject: str | None = None,
) -> Draft:
    """Human review: approve/reject (optionally after editing). Nothing is sent."""
    if decision not in ("approved", "rejected", "pending_review"):
        raise ValueError("decision must be approved, rejected or pending_review")
    draft = s.get(Draft, draft_id)
    if draft is None:
        raise PipelineError(f"draft {draft_id} not found")
    if body is not None:
        draft.body = body
        draft.word_count = draft_body_words(body)
    if subject is not None:
        draft.subject = subject
    draft.status = decision
    draft.reviewer_note = note
    draft.reviewed_at = now if decision != "pending_review" else None
    s.flush()
    return draft


def funnel(s: Session) -> dict[str, int]:
    """accounts → scored → signalled → task created → draft approved."""

    def count(stmt: Any) -> int:
        return int(s.scalar(stmt) or 0)

    return {
        "accounts": count(select(func.count(Company.id))),
        "scored": count(select(func.count(func.distinct(FitScore.company_id)))),
        "signalled": count(
            select(func.count(func.distinct(Signal.company_id))).where(
                Signal.signal_type != "irrelevant"
            )
        ),
        "task_created": count(
            select(func.count(func.distinct(Brief.company_id)))
            .join(Draft, Draft.brief_id == Brief.id)
            .where(Draft.hubspot_task_id.is_not(None))
        ),
        "draft_approved": count(
            select(func.count(func.distinct(Brief.company_id)))
            .join(Draft, Draft.brief_id == Brief.id)
            .where(Draft.status == "approved")
        ),
    }


__all__ = ["render_brief_markdown"]
