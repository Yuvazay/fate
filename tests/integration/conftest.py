"""Integration fixtures: a throwaway Postgres (TEST_DATABASE_URL), migrated with Alembic.

Start it with ``docker compose --profile test up -d postgres_test``. Tests are skipped (not
failed) when it is unreachable. The database is wiped: never point this at real data.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from radar.config import PROJECT_ROOT, Settings

DEFAULT_URL = "postgresql+psycopg://radar:radar@localhost:5433/radar_test"
TEST_URL = os.environ.get("TEST_DATABASE_URL", DEFAULT_URL)

pytestmark = pytest.mark.integration


def _reachable(url: str) -> bool:
    try:
        eng = create_engine(url, connect_args={"connect_timeout": 3})
        with eng.connect() as c:
            c.execute(text("select 1"))
        eng.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def pg_url() -> str:
    if "radar_test" not in TEST_URL and "test" not in TEST_URL.rsplit("/", 1)[-1]:
        pytest.exit("TEST_DATABASE_URL must point at a database whose name contains 'test'")
    if not _reachable(TEST_URL):
        pytest.skip(f"test Postgres not reachable at {TEST_URL.split('@')[-1]}")
    return TEST_URL


def reset_schema(url: str) -> None:
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    eng.dispose()


def migrate(url: str, revision: str = "head") -> None:
    from alembic import command

    from radar.cli import alembic_config

    command.upgrade(alembic_config(url), revision)


@pytest.fixture(scope="session")
def migrated(pg_url: str) -> str:
    reset_schema(pg_url)
    migrate(pg_url)
    return pg_url


TABLES = (
    "drafts, briefs, priority_scores, fit_scores, signals, eval_labels, extracted_fields, "
    "esg_snapshots, filings, companies, workflow_runs, api_usage"
)


@pytest.fixture
def sf(migrated: str) -> Iterator[sessionmaker[Session]]:
    eng = create_engine(migrated)
    with eng.begin() as c:
        c.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    yield sessionmaker(bind=eng, expire_on_commit=False)
    eng.dispose()


VALUE_PROPS = """approved_by: Test Owner
approved_on: 2026-12-01

## Module: Maintenance Suite
- source: https://example.test/maintenance
- needs: maintenance_compliance, audit_trail
- claim: Keeps maintenance records for every site in one place.

## Module: Energy Analytics
- source: https://example.test/energy
- needs: energy_management
"""


@pytest.fixture
def settings(tmp_path: Path, migrated: str) -> Settings:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "facilio_value_props.md").write_text(VALUE_PROPS, encoding="utf-8")
    (docs / "eval_log.md").write_text("# Eval log\n", encoding="utf-8")
    data = tmp_path / "data"
    (data / "eval" / "labels").mkdir(parents=True)
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=migrated,
        llm_provider="ollama",
        llm_model="fake-model",
        data_dir=data,
        docs_dir=docs,
        prompts_dir=PROJECT_ROOT / "prompts",
        llm_daily_request_limit=100,
        hubspot_daily_request_limit=100,
        hubspot_private_app_token="tok",  # type: ignore[arg-type]
        http_min_interval_seconds=0,
    )


@pytest.fixture
def fixture_copy(fixture_pdf: Path, tmp_path: Path) -> Path:
    dst = tmp_path / "manual" / "fixture_brsr.pdf"
    dst.parent.mkdir()
    shutil.copy(fixture_pdf, dst)
    return dst
