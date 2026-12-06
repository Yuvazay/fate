"""Migrations on a DB with data, workflow_runs logging, and the CLI end to end (fakes injected)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic import command
from fakes import FakeHubSpot, llm_router
from sqlalchemy import func, select, text
from typer.testing import CliRunner

from helpers import FakeProvider, FakeResponse, FakeSession
from radar import cli
from radar.cli import Ctx, alembic_config, app, set_context_factory
from radar.crm.hubspot import HubSpotClient
from radar.db.models import (
    ApiUsage,
    Company,
    ExtractedField,
    Filing,
    FitScore,
    Signal,
    WorkflowRun,
)
from radar.http import PoliteFetcher
from radar.llm.client import DiskCache, LLMClient
from radar.runs import track_run
from radar.usage import DbUsage

pytestmark = pytest.mark.integration
runner = CliRunner()


def test_downgrade_and_upgrade_with_data(sf, migrated) -> None:
    with sf() as s:
        s.add(Company(name="Keep Me", isin="INE999"))
        s.commit()
    cfg = alembic_config(migrated)
    command.downgrade(cfg, "-1")  # drops the view only
    with sf() as s:
        assert s.execute(text("select to_regclass('eval_accuracy')")).scalar() is None
    command.upgrade(cfg, "head")
    with sf() as s:
        assert s.scalar(select(Company.name)) == "Keep Me"
        assert s.execute(text("select count(*) from eval_accuracy")).scalar() == 0


def test_db_constraints(sf) -> None:
    from sqlalchemy.exc import IntegrityError

    with sf() as s:
        c = Company(name="A")
        s.add(c)
        s.flush()
        s.add(
            Filing(
                company_id=c.id,
                fiscal_year="FY2024-25",
                doc_type="10K",
                source_url="u",
                file_path="p",
                file_hash="h",
            )
        )
        with pytest.raises(IntegrityError):
            s.flush()


def test_track_run_records_success_and_failure(sf) -> None:
    with track_run(sf, "demo", dry_run=True, params={"a": 1}) as h:
        h.summary = {"n": 3, "path": Path("x")}
    with pytest.raises(RuntimeError), track_run(sf, "boom", dry_run=False):
        raise RuntimeError("bad")
    with sf() as s:
        runs = s.scalars(select(WorkflowRun).order_by(WorkflowRun.id)).all()
    assert [(r.command, r.status, r.dry_run) for r in runs] == [
        ("demo", "success", True),
        ("boom", "failed", False),
    ]
    assert runs[0].summary == {"n": 3, "path": "x"} and runs[0].finished_at is not None
    assert "RuntimeError: bad" in (runs[1].error or "")


# ------------------------------------------------------------------ CLI -------------------


@pytest.fixture
def cli_ctx(sf, settings):
    hub = FakeHubSpot()

    def llm_factory(ctx: Ctx) -> LLMClient:
        p = FakeProvider(llm_router)
        p.metered = False
        return LLMClient(
            p,
            default_model="fake-model",
            usage=DbUsage(ctx.sf),
            daily_limit=None,
            cache=DiskCache(ctx.settings.llm_cache_dir),
        )

    def fetcher_factory(ctx: Ctx) -> PoliteFetcher:
        def handler(m, u, kw):
            if u.endswith("robots.txt"):
                return FakeResponse(404)
            return FakeResponse(raw=b"<rss><channel></channel></rss>")

        return PoliteFetcher("UA", min_interval=0, session=FakeSession(handler))  # type: ignore[arg-type]

    def hubspot_factory(ctx: Ctx) -> HubSpotClient:
        return HubSpotClient(
            "tok",
            usage=ctx.usage,
            daily_limit=100,
            session=FakeSession(hub),  # type: ignore[arg-type]
            sleep=lambda _: None,
            min_interval=0,
        )

    set_context_factory(
        lambda: Ctx(
            settings,
            sf,
            llm_factory=llm_factory,
            fetcher_factory=fetcher_factory,
            hubspot_factory=hubspot_factory,
        )
    )
    yield hub
    set_context_factory(None)


def run(*args: str) -> str:
    result = runner.invoke(app, list(args), catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def test_cli_end_to_end(cli_ctx, sf, settings, fixture_copy: Path, tmp_path: Path) -> None:
    universe = tmp_path / "universe.csv"
    universe.write_text(
        "name,isin,sector,website,fiscal_year,doc_type,filing_url,local_path\n"
        f"Fixture Realty Ltd,INE000FIX001,Real estate,https://fixture-realty.test,FY2024-25,BRSR,"
        f"https://filings.example.test/fixr.pdf,{fixture_copy}\n",
        encoding="utf-8",
    )

    out = run("ingest", "filings", "--list", str(universe), "--dry-run")
    assert "[dry-run] ingest filings: success" in out
    with sf() as s:
        assert s.scalar(select(func.count(Company.id))) == 0  # dry run wrote nothing

    out = run("ingest", "filings", "--list", str(universe))
    assert "filings_new: 1" in out
    run("parse", "--all")
    out = run("extract", "--all", "--prompt-version", "v1", "--dry-run")
    assert "planned_calls: 6" in out
    with sf() as s:
        assert s.scalar(select(func.count(ExtractedField.id))) == 0
    out = run("extract", "--all", "--prompt-version", "v1")
    assert "groups_called: 6" in out and "llm_requests: 6" in out
    assert "quota used today: fake=6" in out
    out = run("validate", "--all")
    assert "unvalidated_found: 0" in out
    out = run("score", "fit", "--all")
    assert '"A": 1' in out
    with sf() as s:
        assert s.scalar(select(FitScore.fit_score)) == 82

    out = run("signals", "run")  # empty RSS from the fake fetcher; no ESG URL
    assert "signals run: success" in out
    with sf() as s:
        company = s.scalars(select(Company)).one()
        s.add(
            Signal(
                company_id=company.id,
                signal_type="esg_report_released",
                title="Fixture Realty releases FY2024-25 BRSR report",
                source="google_news",
                llm_confidence=0.9,
                dedupe_key="test-signal-1",
            )
        )
        s.commit()
        cid = company.id
    out = run("score", "priority", "--all")
    assert '"act_now": 1' in out
    out = run("brief", "generate", "--company-id", str(cid))
    assert '"passed"' in out
    out = run("draft", "generate", "--brief-id", "1")
    assert '"passed"' in out
    out = run("sync", "hubspot", "--all", "--check-properties")
    assert "missing_properties: []" in out
    out = run("sync", "hubspot", "--all")
    assert "tasks_created: 1" in out and len(cli_ctx.tasks) == 1
    run("sync", "hubspot", "--all")
    assert len(cli_ctx.tasks) == 1
    out = run("draft", "review", "--draft-id", "1", "--decision", "approved")
    assert '"approved"' in out
    out = run("report", "funnel")
    assert "draft_approved: 1" in out

    labels = settings.data_dir / "eval" / "labels" / "f.json"
    with sf() as s:
        file_hash = s.scalar(select(Filing.file_hash))
    labels.write_text(
        json.dumps(
            {
                "file_hash": file_hash,
                "labelled_by": "t",
                "fields": {
                    "total_energy_consumption": {
                        "status": "found",
                        "value": "1,47,600",
                        "unit": "GJ",
                        "page": 3,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    run("eval", "label-import")
    out = run("eval", "run", "--prompt-version", "v1", "--log", "baseline v1", "--decision", "keep")
    assert "overall: 100.0%" in out
    log_text = (settings.docs_dir / "eval_log.md").read_text(encoding="utf-8")
    assert ": baseline v1" in log_text and "decision: keep" in log_text
    assert list((settings.data_dir / "eval" / "results").glob("*_v1.json"))

    with sf() as s:
        runs = s.scalars(select(WorkflowRun)).all()
        assert {r.status for r in runs} == {"success"}
        assert any(r.dry_run for r in runs)
        assert s.scalar(select(func.count(ApiUsage.id))) > 0


def test_cli_rejects_bad_arguments(cli_ctx) -> None:
    result = runner.invoke(app, ["parse"])
    assert result.exit_code != 0 and "--filing-id N or --all" in result.output
    result = runner.invoke(app, ["extract", "--all", "--prompt-version", "v1", "--group", "x"])
    assert result.exit_code != 0
    result = runner.invoke(app, ["signals", "run", "--no-top25"])
    assert result.exit_code != 0


def test_cli_hubspot_missing_properties_stops(cli_ctx, sf) -> None:
    cli_ctx.props = ("radar_fit_score",)
    out = run("sync", "hubspot", "--all")
    assert "sync hubspot: stopped" in out and "radar_tier" in out


def test_cli_brief_refuses_without_approval(cli_ctx, sf, settings) -> None:
    settings.value_props_path.write_text("approved_by:\napproved_on:\n", encoding="utf-8")
    with sf() as s:
        s.add(Company(name="X"))
        s.commit()
    result = runner.invoke(app, ["brief", "generate", "--company-id", "1"])
    assert result.exit_code == 1
    assert "brief generate: failed" in result.output and "not approved" in result.output
    with sf() as s:
        failed = s.scalars(select(WorkflowRun)).one()
    assert failed.status == "failed"


def test_cli_db_upgrade(cli_ctx) -> None:
    out = run("db", "upgrade")
    assert "db upgrade: success" in out
    assert cli is not None
