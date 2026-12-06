"""HubSpot sync orchestration (CLAUDE.md 11.4). Idempotent.

Per company: match (stored id → domain → name) or create → collect radar_* properties →
one batch update. For ``act_now`` accounts with a draft that passed validation, create one
task per (company, signal): idempotency is checked first locally (``drafts.hubspot_task_id``)
and then remotely by the task subject, which embeds the company and signal ids. The draft goes
into the task body for a human to review; nothing is sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from radar.crm.hubspot import HubSpotClient
from radar.db.models import Brief, Company, Draft, PriorityScore, Signal
from radar.db.repo import latest_fit_score

MAX_TASK_BODY = 60_000


@dataclass
class SyncSummary:
    companies_matched: int = 0
    companies_created: int = 0
    companies_updated: int = 0
    tasks_created: int = 0
    tasks_existing: int = 0
    skipped: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)


def domain_of(website: str | None) -> str | None:
    if not website:
        return None
    netloc = urlsplit(website if "//" in website else f"https://{website}").hostname or ""
    return netloc.lower().removeprefix("www.") or None


def task_subject(company: Company, signal: Signal) -> str:
    label = (signal.title or signal.signal_type or "signal").strip()
    if len(label) > 80:
        label = label[:77] + "..."
    return f"Reach out: {company.name} — {label} [radar c{company.id}/s{signal.id}]"


def task_body(brief_markdown: str, draft: Draft) -> str:
    body = (
        f"{brief_markdown}\n\n---\nDRAFT EMAIL (pending human review; not sent)\n"
        f"Subject: {draft.subject}\n\n{draft.body}\n\n"
        f"[radar draft id {draft.id}; status {draft.status}]"
    )
    return body[:MAX_TASK_BODY]


def _latest_priority(s: Session, company_id: int) -> PriorityScore | None:
    return s.scalars(
        select(PriorityScore)
        .where(PriorityScore.company_id == company_id)
        .order_by(PriorityScore.computed_at.desc(), PriorityScore.id.desc())
    ).first()


def company_properties(s: Session, company: Company, dashboard_base_url: str) -> dict[str, str]:
    props: dict[str, str] = {}
    fit = latest_fit_score(s, company.id)
    if fit is not None:
        props["radar_fit_score"] = str(fit.fit_score)
        props["radar_tier"] = fit.tier
        props["radar_reason"] = fit.reason[:65000]
    prio = _latest_priority(s, company.id)
    if prio is not None:
        props["radar_priority"] = prio.priority
        if prio.top_signal_id is not None:
            sig = s.get(Signal, prio.top_signal_id)
            if sig is not None:
                props["radar_last_trigger"] = (sig.title or sig.signal_type)[:250]
                when = sig.published_at or sig.detected_at
                props["radar_last_trigger_date"] = when.date().isoformat()
    if dashboard_base_url:
        props["radar_brief_url"] = f"{dashboard_base_url.rstrip('/')}/?company_id={company.id}"
    return props


def sync_hubspot(
    s: Session,
    client: HubSpotClient | None,
    companies: list[Company],
    *,
    brief_renderer: object | None = None,
    dashboard_base_url: str = "",
    now: datetime,
    dry_run: bool = False,
) -> SyncSummary:
    """Sync scores and act_now tasks. ``brief_renderer(brief) -> str`` renders brief markdown."""
    summary = SyncSummary()
    updates: dict[str, dict[str, str]] = {}
    for company in companies:
        props = company_properties(s, company, dashboard_base_url)
        if not props:
            summary.skipped.append(f"{company.name}: not scored yet")
            continue
        if dry_run or client is None:
            summary.planned.append(f"{company.name}: update {sorted(props)}")
            continue
        hs_id = company.hubspot_company_id
        if not hs_id:
            hs_id = client.find_company(domain=domain_of(company.website), name=company.name)
            if hs_id:
                summary.companies_matched += 1
            else:
                hs_id = client.create_company(name=company.name, domain=domain_of(company.website))
                summary.companies_created += 1
            company.hubspot_company_id = hs_id
            s.flush()
        updates[hs_id] = props
    if updates and client is not None and not dry_run:
        summary.companies_updated = client.batch_update_companies(updates)

    # Tasks for act_now accounts with a validated draft.
    for company in companies:
        prio = _latest_priority(s, company.id)
        if prio is None or prio.priority != "act_now" or prio.top_signal_id is None:
            continue
        signal = s.get(Signal, prio.top_signal_id)
        rows = s.execute(
            select(Draft, Brief)
            .join(Brief, Draft.brief_id == Brief.id)
            .where(
                Brief.company_id == company.id,
                Brief.signal_id == prio.top_signal_id,
                Brief.validation_status == "passed",
                Draft.validation_status == "passed",
                Draft.status != "rejected",
            )
            .order_by(Draft.id.desc())
        ).first()
        if signal is None or rows is None:
            summary.skipped.append(f"{company.name}: act_now but no validated brief+draft")
            continue
        draft, brief = rows
        if draft.hubspot_task_id:
            summary.tasks_existing += 1
            continue
        subject = task_subject(company, signal)
        if dry_run or client is None:
            summary.planned.append(f"{company.name}: create task {subject!r}")
            continue
        if not company.hubspot_company_id:
            summary.skipped.append(f"{company.name}: no HubSpot company id")
            continue
        existing = client.find_task_by_subject(subject)
        if existing:
            draft.hubspot_task_id = existing
            summary.tasks_existing += 1
            continue
        markdown = brief_renderer(brief) if callable(brief_renderer) else ""
        draft.hubspot_task_id = client.create_task(
            company_id=company.hubspot_company_id,
            subject=subject,
            body=task_body(markdown, draft),
            timestamp_ms=int(now.timestamp() * 1000),
        )
        s.flush()
        summary.tasks_created += 1
    return summary
