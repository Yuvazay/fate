"""``radar`` command line (CLAUDE.md 13).

Every command is idempotent, supports ``--dry-run`` (no DB writes, no LLM/API calls), is
logged to ``workflow_runs`` and prints a short summary including today's quota use.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import typer
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from radar.config import PROJECT_ROOT, Settings, get_settings
from radar.db.models import ApiUsage, Brief, Company, Filing
from radar.db.session import make_session_factory
from radar.runs import RunHandle, track_run
from radar.usage import NOT_COUNTED_STATUSES, DbUsage

app = typer.Typer(
    help="Facilio Account Radar: BRSR evidence -> fit, timing -> briefs for review.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
db_app = typer.Typer(help="Database migrations.", no_args_is_help=True)
ingest_app = typer.Typer(help="Company universe and filing download.", no_args_is_help=True)
eval_app = typer.Typer(help="Extraction evaluation against hand labels.", no_args_is_help=True)
score_app = typer.Typer(help="Fit and priority scoring (rules only).", no_args_is_help=True)
signals_app = typer.Typer(help="Signal watcher (top 25 only).", no_args_is_help=True)
brief_app = typer.Typer(help="Sales briefs.", no_args_is_help=True)
draft_app = typer.Typer(help="Outreach drafts (never sent).", no_args_is_help=True)
sync_app = typer.Typer(help="HubSpot sync.", no_args_is_help=True)
report_app = typer.Typer(help="Reports.", no_args_is_help=True)
for sub, name in (
    (db_app, "db"),
    (ingest_app, "ingest"),
    (eval_app, "eval"),
    (score_app, "score"),
    (signals_app, "signals"),
    (brief_app, "brief"),
    (draft_app, "draft"),
    (sync_app, "sync"),
    (report_app, "report"),
):
    app.add_typer(sub, name=name)

DryRun = typer.Option(False, "--dry-run", help="Show what would happen; write nothing.")


# ---------------------------------------------------------------- plumbing ---------------


class Ctx:
    """Runtime dependencies. The optional factories let tests inject fakes (a scripted LLM, a
    fake HTTP session, a mocked HubSpot); in normal runs they are None and real clients are
    built from settings."""

    def __init__(
        self,
        settings: Settings,
        sf: sessionmaker[Session],
        *,
        llm_factory: Callable[[Ctx], Any] | None = None,
        fetcher_factory: Callable[[Ctx], Any] | None = None,
        hubspot_factory: Callable[[Ctx], Any] | None = None,
    ) -> None:
        self.settings = settings
        self.sf = sf
        self.usage = DbUsage(sf)
        self.llm_factory = llm_factory
        self.fetcher_factory = fetcher_factory
        self.hubspot_factory = hubspot_factory

    def fetcher(self) -> Any:
        from radar.http import PoliteFetcher

        if self.fetcher_factory is not None:
            return self.fetcher_factory(self)
        return PoliteFetcher(
            self.settings.user_agent, min_interval=self.settings.http_min_interval_seconds
        )


_ctx_factory: Callable[[], Ctx] | None = None


def set_context_factory(factory: Callable[[], Ctx] | None) -> None:
    """Tests inject their own settings/session factory here."""
    global _ctx_factory
    _ctx_factory = factory


def get_ctx() -> Ctx:
    if _ctx_factory is not None:
        return _ctx_factory()
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s"
    )
    return Ctx(settings, make_session_factory(settings.database_url))


@contextmanager
def command(name: str, dry_run: bool, **params: Any) -> Iterator[tuple[Ctx, Session, RunHandle]]:
    """Open a session and a workflow_runs record; commit unless dry-run; print the summary."""
    from radar.pipeline import PipelineError

    ctx = get_ctx()
    try:
        with track_run(ctx.sf, name, dry_run=dry_run, params=params) as handle, ctx.sf() as s:
            try:
                yield ctx, s, handle
                if dry_run:
                    s.rollback()
                else:
                    s.commit()
            except BaseException:
                s.rollback()
                raise
    except PipelineError as exc:
        # A precondition failed (recorded as 'failed' in workflow_runs); no traceback needed.
        typer.echo(f"{name}: failed - {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _print_summary(name, handle, ctx, dry_run)


def _print_summary(name: str, handle: RunHandle, ctx: Ctx, dry_run: bool) -> None:
    prefix = "[dry-run] " if dry_run else ""
    typer.echo(f"{prefix}{name}: {handle.status}")
    for key, value in handle.summary.items():
        if isinstance(value, list | tuple) and len(value) > 15:
            shown = [*list(value[:15]), f"... {len(value) - 15} more"]
            typer.echo(f"  {key}: {json.dumps(shown, default=str)}")
        else:
            typer.echo(f"  {key}: {json.dumps(value, default=str)}")
    typer.echo(f"  quota used today: {quota_line(ctx)}")


def quota_line(ctx: Ctx) -> str:
    start = datetime.combine(datetime.now(UTC).date(), datetime.min.time(), tzinfo=UTC)
    limits = {
        "gemini": ctx.settings.llm_daily_request_limit,
        "groq": ctx.settings.llm_daily_request_limit,
        "adzuna": ctx.settings.adzuna_daily_request_limit,
        "hubspot": ctx.settings.hubspot_daily_request_limit,
    }
    with ctx.sf() as s:
        rows = s.execute(
            select(ApiUsage.provider, func.sum(ApiUsage.requests))
            .where(ApiUsage.created_at >= start, ApiUsage.status.not_in(NOT_COUNTED_STATUSES))
            .group_by(ApiUsage.provider)
        ).all()
    if not rows:
        return "none"
    return ", ".join(
        f"{p}={n}" + (f"/{limits[p]}" if limits.get(p) else "") for p, n in sorted(rows)
    )


def _summary(obj: Any) -> dict[str, Any]:
    return {k: v for k, v in vars(obj).items()}


def _llm(ctx: Ctx, dry_run: bool) -> Any:
    if dry_run:
        return None
    if ctx.llm_factory is not None:
        return ctx.llm_factory(ctx)
    from radar.llm import build_client

    return build_client(ctx.settings, ctx.usage)


def _filings(s: Session, filing_id: int | None, all_: bool) -> list[Filing]:
    if filing_id is None and not all_:
        raise typer.BadParameter("give --filing-id N or --all")
    stmt = select(Filing).order_by(Filing.id)
    if filing_id is not None:
        stmt = stmt.where(Filing.id == filing_id)
    rows = list(s.scalars(stmt).all())
    if filing_id is not None and not rows:
        raise typer.BadParameter(f"filing {filing_id} not found")
    return rows


def _companies(
    s: Session, company_id: int | None, all_: bool, top25: bool = False
) -> list[Company]:
    if company_id is None and not all_ and not top25:
        raise typer.BadParameter("give --company-id N, --all or --top25")
    stmt = select(Company).order_by(Company.id)
    if company_id is not None:
        stmt = stmt.where(Company.id == company_id)
    elif top25:
        stmt = stmt.where(Company.in_top25.is_(True))
    return list(s.scalars(stmt).all())


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------- db ---------------------


def alembic_config(url: str) -> Any:
    from alembic.config import Config

    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    cfg.attributes["url"] = url
    cfg.attributes["configure_logger"] = False
    return cfg


@db_app.command("upgrade")
def db_upgrade(revision: str = typer.Argument("head"), dry_run: bool = DryRun) -> None:
    """Run Alembic migrations (``--dry-run`` prints the SQL instead)."""
    from alembic import command as alembic_command

    ctx = get_ctx()
    cfg = alembic_config(ctx.settings.database_url)
    if dry_run:
        alembic_command.upgrade(cfg, revision, sql=True)
        return
    alembic_command.upgrade(cfg, revision)
    with track_run(ctx.sf, "db upgrade", dry_run=False, params={"revision": revision}) as h:
        h.summary = {"upgraded_to": revision}
    typer.echo(f"db upgrade: success (-> {revision})")


# ---------------------------------------------------------------- ingest -----------------


@ingest_app.command("filings")
def ingest_filings(
    list_file: Path = typer.Option(
        ...,
        "--list",
        exists=True,
        dir_okay=False,
        help="Universe CSV (see data/universe.example.csv).",
    ),
    dry_run: bool = DryRun,
) -> None:
    """Upsert companies and download + hash their filings (skips stored hashes)."""
    from radar.ingest.filings import ingest_universe, read_universe

    rows = read_universe(list_file)
    with command("ingest filings", dry_run, list=str(list_file)) as (ctx, s, h):
        fetcher = ctx.fetcher()
        result = ingest_universe(
            s,
            rows,
            filings_dir=ctx.settings.filings_dir,
            fetcher=fetcher,
            dry_run=dry_run,
            base_dir=list_file.parent,
        )
        h.summary = _summary(result)
        h.summary["http_requests"] = fetcher.requests_made


# ---------------------------------------------------------------- parse / extract --------


@app.command("parse")
def parse_cmd(
    filing_id: int | None = typer.Option(None, "--filing-id"),
    all_: bool = typer.Option(False, "--all"),
    force: bool = typer.Option(False, "--force", help="Re-parse even if the cache is current."),
    dry_run: bool = DryRun,
) -> None:
    """Extract per-page text (OCR fallback) and table text into the text cache."""
    from radar.pipeline import parse_filings

    with command("parse", dry_run, filing_id=filing_id, all=all_) as (ctx, s, h):
        h.summary = _summary(
            parse_filings(
                s,
                _filings(s, filing_id, all_),
                ctx.settings.text_cache_dir,
                force=force,
                dry_run=dry_run,
            )
        )


@app.command("extract")
def extract_cmd(
    prompt_version: str = typer.Option(..., "--prompt-version", help="e.g. v1"),
    filing_id: int | None = typer.Option(None, "--filing-id"),
    all_: bool = typer.Option(False, "--all"),
    group: list[str] = typer.Option(None, "--group", help="Limit to field group(s)."),
    dry_run: bool = DryRun,
) -> None:
    """LLM extraction of field groups from candidate pages (cached; stops cleanly on quota)."""
    from radar.extract.fields import GROUPS
    from radar.pipeline import extract_filings

    groups = tuple(group) if group else GROUPS
    unknown = [g for g in groups if g not in GROUPS]
    if unknown:
        raise typer.BadParameter(f"unknown group(s) {unknown}; choose from {GROUPS}")
    with command(
        "extract", dry_run, prompt_version=prompt_version, filing_id=filing_id, groups=list(groups)
    ) as (ctx, s, h):
        llm = _llm(ctx, dry_run)
        result = extract_filings(
            s,
            _filings(s, filing_id, all_),
            llm=llm,
            prompts_dir=ctx.settings.prompts_dir,
            prompt_version=prompt_version,
            cache_root=ctx.settings.text_cache_dir,
            groups=groups,
            dry_run=dry_run,
        )
        h.summary = _summary(result)
        if llm is not None:
            h.summary["llm_requests"] = llm.requests_made
            h.summary["llm_cache_hits"] = llm.cache_hits
        if result.stopped_reason:
            h.status = "stopped"


@app.command("validate")
def validate_cmd(
    all_: bool = typer.Option(False, "--all"),
    filing_id: int | None = typer.Option(None, "--filing-id"),
    prompt_version: str | None = typer.Option(
        None, "--prompt-version", help="Default: latest per filing."
    ),
    dry_run: bool = DryRun,
) -> None:
    """Quote-on-page, number-in-quote, range and cross-field checks; sets ``validated``."""
    from radar.pipeline import validate_filings

    with command("validate", dry_run, prompt_version=prompt_version) as (ctx, s, h):
        h.summary = _summary(
            validate_filings(
                s,
                _filings(s, filing_id, all_),
                ctx.settings.text_cache_dir,
                prompt_version,
                dry_run=dry_run,
            )
        )


# ---------------------------------------------------------------- eval -------------------


def _labels_dir(ctx: Ctx, labels: Path | None) -> Path:
    return labels or ctx.settings.data_dir / "eval" / "labels"


@eval_app.command("label-import")
def eval_label_import(
    labels: Path | None = typer.Option(None, "--labels", help="Default: data/eval/labels"),
    dry_run: bool = DryRun,
) -> None:
    """Load hand-label JSON files into ``eval_labels``."""
    from radar.eval.labels import import_labels, load_label_files

    with command("eval label-import", dry_run) as (ctx, s, h):
        files = load_label_files(_labels_dir(ctx, labels))
        h.summary = {"label_files": len(files)}
        h.summary.update(import_labels(s, files))


@eval_app.command("run")
def eval_run(
    prompt_version: str = typer.Option(..., "--prompt-version"),
    labels: Path | None = typer.Option(None, "--labels", help="Default: data/eval/labels"),
    field_names: list[str] = typer.Option(None, "--field", help="Limit to field(s)."),
    tolerance: float = typer.Option(0.01, "--tolerance", help="Relative numeric tolerance."),
    log: str | None = typer.Option(
        None, "--log", help="Append an entry to docs/eval_log.md with this title."
    ),
    decision: str = typer.Option("pending", "--decision", help="keep | revert | pending"),
    dry_run: bool = DryRun,
) -> None:
    """Per-field accuracy (status, value, page) and every miss with its reason."""
    from radar.eval.labels import load_label_files
    from radar.eval.runner import (
        format_report,
        log_entry,
        previous_results,
        run_eval,
        save_results,
    )

    with command("eval run", dry_run, prompt_version=prompt_version) as (ctx, s, h):
        files = load_label_files(_labels_dir(ctx, labels))
        if not files:
            raise typer.BadParameter("no label files found")
        report = run_eval(
            s,
            files,
            prompt_version=prompt_version,
            text_cache_root=ctx.settings.text_cache_dir,
            tolerance=Decimal(str(tolerance)),
            fields=set(field_names) if field_names else None,
        )
        previous = previous_results(ctx.settings.data_dir, report.label_set_hash)
        typer.echo(format_report(report, previous))
        if not dry_run:
            saved = save_results(report, ctx.settings.data_dir)
            h.summary["results_file"] = str(saved)
            if log:
                entry = log_entry(report, log, previous, decision, _now().date().isoformat())
                log_path = ctx.settings.docs_dir / "eval_log.md"
                with log_path.open("a", encoding="utf-8") as fh:
                    fh.write(entry)
                h.summary["logged_to"] = str(log_path)
        h.summary.update(
            {"overall": report.overall, "docs": report.n_docs, "misses": report.miss_counts()}
        )


# ---------------------------------------------------------------- scoring ----------------


@score_app.command("fit")
def score_fit(
    all_: bool = typer.Option(False, "--all"),
    company_id: int | None = typer.Option(None, "--company-id"),
    dry_run: bool = DryRun,
) -> None:
    """Rules-based fit score for each company's primary filing; marks the top 25."""
    from radar.pipeline import score_fit_all

    with command("score fit", dry_run, company_id=company_id) as (_ctx, s, h):
        h.summary = _summary(score_fit_all(s, _companies(s, company_id, all_), dry_run=dry_run))


@score_app.command("priority")
def score_priority(
    all_: bool = typer.Option(False, "--all"),
    company_id: int | None = typer.Option(None, "--company-id"),
    dry_run: bool = DryRun,
) -> None:
    """Priority = fit gated by timing (timing recomputed now from signal ages)."""
    from radar.pipeline import score_priority_all

    with command("score priority", dry_run, company_id=company_id) as (_ctx, s, h):
        h.summary = _summary(
            score_priority_all(s, _companies(s, company_id, all_), _now(), dry_run=dry_run)
        )


# ---------------------------------------------------------------- signals ----------------


@signals_app.command("run")
def signals_run(
    top25: bool = typer.Option(
        True, "--top25/--no-top25", help="Signals run only for the top 25 (CLAUDE.md 10)."
    ),
    company_id: int | None = typer.Option(None, "--company-id"),
    source: list[str] = typer.Option(None, "--source", help="news | esg | jobs"),
    dry_run: bool = DryRun,
) -> None:
    """News -> ESG page diff -> jobs for the top-25 accounts."""
    from radar.signals.classify import load_classify_prompt
    from radar.signals.jobs import AdzunaClient, AdzunaQuotaError
    from radar.signals.runner import run_signals

    sources = tuple(source) if source else ("news", "esg", "jobs")
    if not top25 and company_id is None:
        raise typer.BadParameter("signals run only for --top25 or one --company-id")
    with command("signals run", dry_run, sources=list(sources)) as (ctx, s, h):
        companies = _companies(s, company_id, False, top25=company_id is None)
        if company_id is not None and companies and not companies[0].in_top25:
            raise typer.BadParameter("signals run only for top-25 accounts (CLAUDE.md 10)")
        st = ctx.settings
        fetcher = ctx.fetcher()
        adzuna = None
        notes: list[str] = []
        if "jobs" in sources and not dry_run:
            try:
                adzuna = AdzunaClient(
                    st.adzuna_app_id.get_secret_value() if st.adzuna_app_id else "",
                    st.adzuna_app_key.get_secret_value() if st.adzuna_app_key else "",
                    usage=ctx.usage,
                    daily_limit=st.adzuna_daily_request_limit,
                    cache_dir=st.http_cache_dir,
                    user_agent=st.user_agent,
                )
            except AdzunaQuotaError as exc:
                notes.append(f"jobs skipped: {exc}")
        llm = _llm(ctx, dry_run) if {"news", "esg"} & set(sources) else None
        result = run_signals(
            s,
            companies,
            fetcher=fetcher,
            llm=llm,
            template=load_classify_prompt(st.prompts_dir),
            adzuna=adzuna,
            now=_now(),
            cache_dir=st.http_cache_dir,
            sources=sources,
            dry_run=dry_run,
        )
        h.summary = _summary(result)
        h.summary["notes"] = notes
        h.summary["http_requests"] = fetcher.requests_made
        if result.stopped_reason:
            h.status = "stopped"


# ---------------------------------------------------------------- briefs & drafts --------


def _value_props(ctx: Ctx) -> Any:
    from radar.briefs.value_props import load_value_props

    return load_value_props(ctx.settings.value_props_path)


@brief_app.command("generate")
def brief_generate(
    company_id: int = typer.Option(..., "--company-id"),
    force: bool = typer.Option(False, "--force", help="Allow a company that is not act_now."),
    dry_run: bool = DryRun,
) -> None:
    """Brief for an act_now company (facts from evidence; LLM writes only the prose)."""
    from radar.pipeline import generate_brief_for

    with command("brief generate", dry_run, company_id=company_id) as (ctx, s, h):
        company = s.get(Company, company_id)
        if company is None:
            raise typer.BadParameter(f"company {company_id} not found")
        h.summary = generate_brief_for(
            s,
            company,
            llm=_llm(ctx, dry_run),
            value_props=_value_props(ctx),
            prompts_dir=ctx.settings.prompts_dir,
            force=force,
            dry_run=dry_run,
        )
        if h.summary.get("status") == "failed":
            h.status = "validation_failed"


@draft_app.command("generate")
def draft_generate(brief_id: int = typer.Option(..., "--brief-id"), dry_run: bool = DryRun) -> None:
    """Draft email (< 100 words) for a validated brief. Status pending_review; never sent."""
    from radar.pipeline import generate_draft_for

    with command("draft generate", dry_run, brief_id=brief_id) as (ctx, s, h):
        brief = s.get(Brief, brief_id)
        if brief is None:
            raise typer.BadParameter(f"brief {brief_id} not found")
        h.summary = generate_draft_for(
            s,
            brief,
            llm=_llm(ctx, dry_run),
            value_props=_value_props(ctx),
            prompts_dir=ctx.settings.prompts_dir,
            dry_run=dry_run,
        )
        if h.summary.get("status") == "failed":
            h.status = "validation_failed"


@draft_app.command("review")
def draft_review(
    draft_id: int = typer.Option(..., "--draft-id"),
    decision: str = typer.Option(..., "--decision", help="approved | rejected | pending_review"),
    note: str | None = typer.Option(None, "--note"),
    dry_run: bool = DryRun,
) -> None:
    """Record a human review decision. Nothing is sent."""
    from radar.pipeline import review_draft

    with command("draft review", dry_run, draft_id=draft_id, decision=decision) as (_c, s, h):
        d = review_draft(s, draft_id, decision, note, _now())
        h.summary = {"draft_id": d.id, "status": d.status}


# ---------------------------------------------------------------- sync -------------------


@sync_app.command("hubspot")
def sync_hubspot_cmd(
    all_: bool = typer.Option(False, "--all"),
    company_id: int | None = typer.Option(None, "--company-id"),
    check_properties: bool = typer.Option(
        False, "--check-properties", help="Only verify the radar_* properties exist."
    ),
    dry_run: bool = DryRun,
) -> None:
    """Sync scores to HubSpot companies and create act_now tasks (idempotent)."""
    from radar.crm.hubspot import HubSpotClient
    from radar.crm.sync import sync_hubspot
    from radar.pipeline import brief_markdown_from_row

    with command("sync hubspot", dry_run, company_id=company_id) as (ctx, s, h):
        st = ctx.settings
        client = None
        if (not dry_run or check_properties) and ctx.hubspot_factory is not None:
            client = ctx.hubspot_factory(ctx)
        elif not dry_run or check_properties:
            client = HubSpotClient(
                (
                    st.hubspot_private_app_token.get_secret_value()
                    if st.hubspot_private_app_token
                    else ""
                ),
                usage=ctx.usage,
                daily_limit=st.hubspot_daily_request_limit,
            )
        if client is not None:
            missing = client.missing_radar_properties()
            if missing:
                h.status = "stopped"
                h.summary = {
                    "missing_properties": missing,
                    "action": "create them by hand in HubSpot (docs/hubspot_setup.md)",
                }
                return
            if check_properties:
                h.summary = {"missing_properties": []}
                return
        companies = _companies(s, company_id, all_)
        h.summary = _summary(
            sync_hubspot(
                s,
                client,
                companies,
                brief_renderer=lambda b: brief_markdown_from_row(s, b),
                dashboard_base_url=st.dashboard_base_url,
                now=_now(),
                dry_run=dry_run,
            )
        )


# ---------------------------------------------------------------- report -----------------


@report_app.command("funnel")
def report_funnel(dry_run: bool = DryRun) -> None:
    """accounts -> scored -> signalled -> task created -> draft approved."""
    from radar.pipeline import funnel

    with command("report funnel", dry_run) as (_ctx, s, h):
        f = funnel(s)
        prev = None
        for stage, n in f.items():
            rate = f" ({100.0 * n / prev:.0f}% of previous)" if prev else ""
            typer.echo(f"{stage:>15}: {n}{rate}")
            prev = n
        h.summary = f


if __name__ == "__main__":  # pragma: no cover
    app()
