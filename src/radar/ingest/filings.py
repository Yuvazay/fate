"""Filing ingestion (CLAUDE.md 7.1): universe CSV → companies + hashed filing PDFs.

Universe CSV columns (header required; see data/universe.example.csv)::

    name,ticker,isin,sector,hq_city,hq_state,website,esg_page_url,fiscal_year,doc_type,
    filing_url,local_path

``filing_url`` is the public source of the PDF. ``local_path`` (optional) points at a PDF the
owner downloaded by hand from that URL (exchange portals often block bots; we never bypass
that). Originals in ``data/filings/`` are never modified or overwritten.
"""

from __future__ import annotations

import csv
import hashlib
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz
from sqlalchemy.orm import Session

from radar.db.models import DOC_TYPES
from radar.db.repo import add_filing, find_filing, upsert_company
from radar.http import PoliteFetcher, RobotsDisallowedError
from radar.parse.pdf import MIN_TEXT_CHARS

log = logging.getLogger(__name__)

REQUIRED_COLUMNS = ("name",)
MAX_PDF_BYTES = 200 * 1024 * 1024


@dataclass
class UniverseRow:
    name: str
    ticker: str | None = None
    isin: str | None = None
    sector: str | None = None
    hq_city: str | None = None
    hq_state: str | None = None
    website: str | None = None
    esg_page_url: str | None = None
    fiscal_year: str | None = None
    doc_type: str = "BRSR"
    filing_url: str | None = None
    local_path: str | None = None

    def company_dict(self) -> dict[str, str | None]:
        return {
            "name": self.name,
            "ticker": self.ticker,
            "isin": self.isin,
            "sector": self.sector,
            "hq_city": self.hq_city,
            "hq_state": self.hq_state,
            "website": self.website,
            "esg_page_url": self.esg_page_url,
        }


@dataclass
class IngestSummary:
    companies: int = 0
    filings_new: int = 0
    filings_existing: int = 0
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)


def read_universe(path: Path) -> list[UniverseRow]:
    """Parse the universe CSV. Raises ValueError for a missing column, bad FY or doc type."""
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"universe file missing columns: {missing}")
        rows: list[UniverseRow] = []
        for i, raw in enumerate(reader, start=2):
            clean = {
                k: (v.strip() if isinstance(v, str) and v.strip() else None)
                for k, v in raw.items()
                if k
            }
            if not clean.get("name"):
                raise ValueError(f"line {i}: name is required")
            doc_type = (clean.get("doc_type") or "BRSR").upper()
            if doc_type not in DOC_TYPES:
                raise ValueError(f"line {i}: doc_type must be one of {DOC_TYPES}")
            fy = clean.get("fiscal_year")
            if fy and not re.fullmatch(r"FY20\d\d-\d\d", fy):
                raise ValueError(f"line {i}: fiscal_year must look like FY2024-25, got {fy!r}")
            rows.append(
                UniverseRow(
                    name=clean["name"] or "",
                    ticker=clean.get("ticker"),
                    isin=clean.get("isin"),
                    sector=clean.get("sector"),
                    hq_city=clean.get("hq_city"),
                    hq_state=clean.get("hq_state"),
                    website=clean.get("website"),
                    esg_page_url=clean.get("esg_page_url"),
                    fiscal_year=fy,
                    doc_type=doc_type,
                    filing_url=clean.get("filing_url"),
                    local_path=clean.get("local_path"),
                )
            )
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pdf_info(path: Path) -> tuple[int, bool]:
    """(page_count, has_text_layer). A text layer = at least one page with real text."""
    with fitz.open(path) as doc:
        count = doc.page_count
        has_text = any(len((p.get_text("text") or "").strip()) >= MIN_TEXT_CHARS for p in doc)
    return count, has_text


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_")


def target_name(row: UniverseRow) -> str:
    key = row.isin or row.ticker or row.name
    return f"{_safe(key)}_{_safe(row.fiscal_year or 'FY')}.pdf"


def place_file(src: Path, filings_dir: Path, name: str, file_hash: str) -> Path:
    """Copy ``src`` into ``filings_dir`` without ever overwriting a different original."""
    filings_dir.mkdir(parents=True, exist_ok=True)
    dest = filings_dir / name
    if dest.exists():
        if sha256_file(dest) == file_hash:
            return dest
        dest = filings_dir / f"{dest.stem}_{file_hash[:8]}{dest.suffix}"
        if dest.exists():
            return dest
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)
    return dest


def download_pdf(fetcher: PoliteFetcher, url: str, tmp_dir: Path) -> Path:
    """Download ``url`` to a temp file. Raises ValueError if it is not a PDF or too large."""
    resp = fetcher.get(url, stream=True)
    if resp.status_code != 200:
        raise ValueError(f"HTTP {resp.status_code}")
    fd, tmp_name = tempfile.mkstemp(suffix=".part", dir=tmp_dir)
    os.close(fd)
    tmp = Path(tmp_name)
    size = 0
    too_large = False
    with tmp.open("wb") as fh:
        for chunk in resp.iter_content(1 << 16):
            size += len(chunk)
            if size > MAX_PDF_BYTES:
                too_large = True
                break
            fh.write(chunk)
    # Files are closed before unlinking (Windows cannot delete an open file).
    if too_large:
        tmp.unlink(missing_ok=True)
        raise ValueError("file larger than limit")
    with tmp.open("rb") as fh:
        magic = fh.read(5)
    if magic != b"%PDF-":
        tmp.unlink(missing_ok=True)
        raise ValueError("response is not a PDF (login page, CAPTCHA or HTML?)")
    return tmp


def ingest_universe(
    s: Session,
    rows: list[UniverseRow],
    *,
    filings_dir: Path,
    fetcher: PoliteFetcher | None,
    dry_run: bool = False,
    base_dir: Path | None = None,
) -> IngestSummary:
    """Upsert companies and ingest each row's filing. Idempotent; skips stored files."""
    summary = IngestSummary()
    filings_dir.mkdir(parents=True, exist_ok=True)
    for row in rows:
        label = f"{row.name} {row.fiscal_year or ''}".strip()
        if dry_run:
            summary.companies += 1
            if row.filing_url and row.fiscal_year:
                source = "local file" if row.local_path else row.filing_url
                summary.planned.append(f"{label}: would ingest from {source}")
            else:
                summary.skipped.append(f"{label}: no filing_url/fiscal_year")
            continue
        company = upsert_company(s, row.company_dict())
        summary.companies += 1
        if not row.filing_url or not row.fiscal_year:
            summary.skipped.append(f"{label}: no filing_url/fiscal_year")
            continue
        existing = find_filing(s, company.id, row.fiscal_year, row.doc_type, row.filing_url)
        if existing is not None and Path(existing.file_path).exists():
            summary.filings_existing += 1
            continue
        tmp: Path | None = None
        try:
            if row.local_path:
                src = Path(row.local_path)
                if not src.is_absolute() and base_dir is not None:
                    src = base_dir / src
                if not src.exists():
                    raise ValueError(f"local_path not found: {src}")
            else:
                if fetcher is None:
                    raise ValueError("no fetcher configured for download")
                tmp = download_pdf(fetcher, row.filing_url, filings_dir)
                src = tmp
            file_hash = sha256_file(src)
            dest = place_file(src, filings_dir, target_name(row), file_hash)
            pages, has_text = pdf_info(dest)
            _, created = add_filing(
                s,
                company_id=company.id,
                fiscal_year=row.fiscal_year,
                doc_type=row.doc_type,
                source_url=row.filing_url,
                file_path=str(dest),
                file_hash=file_hash,
                page_count=pages,
                has_text_layer=has_text,
            )
            if created:
                summary.filings_new += 1
            else:
                summary.filings_existing += 1
        except (RobotsDisallowedError, ValueError, OSError, RuntimeError) as exc:
            summary.failed.append(f"{label}: {exc}")
            log.warning("ingest failed for %s: %s", label, exc)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
    return summary
