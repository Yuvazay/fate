"""PDF → per-page text cache (CLAUDE.md 7.2).

- Text per page with PyMuPDF; page numbers are the 1-based PDF index.
- Pages with no or tiny text layer are OCR'd with Tesseract (only those pages), flagged ocr.
- Pages that look tabular also get pdfplumber table text, cached next to the page text.
- Cache: ``{text_cache}/{filing_id}/page_{n}.txt``, ``page_{n}.tables.txt``, ``meta.json``.

Raw PDFs are only read, never modified (CLAUDE.md rule 11).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pymupdf as fitz

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 30
OCR_DPI = 300
_PRINTED_PAGE_RE = re.compile(r"^(?:page\s*)?(\d{1,4})(?:\s*\|.*)?$", re.IGNORECASE)


class OcrUnavailableError(RuntimeError):
    """Raised when Tesseract is not installed or not on PATH."""


OcrFn = Callable[[fitz.Page], str]


@dataclass
class PageText:
    number: int
    text: str
    ocr: bool = False
    ocr_failed: bool = False
    printed_page: str | None = None
    tabular: bool = False
    tables_text: str | None = None

    @property
    def full_text(self) -> str:
        """Page text plus table text: everything a quote may legitimately come from."""
        return self.text if not self.tables_text else f"{self.text}\n{self.tables_text}"


def tesseract_ocr(page: fitz.Page) -> str:
    """OCR one page with Tesseract via pytesseract. Raises OcrUnavailableError if missing."""
    try:
        import pytesseract
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise OcrUnavailableError(str(exc)) from exc
    pix = page.get_pixmap(dpi=OCR_DPI)
    mode = "RGBA" if pix.alpha else "RGB"
    image = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    try:
        return str(pytesseract.image_to_string(image))
    except pytesseract.TesseractNotFoundError as exc:
        raise OcrUnavailableError("tesseract binary not found on PATH") from exc


def detect_printed_page(text: str) -> str | None:
    """Return the printed page number if the first or last short lines carry one."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for line in lines[-3:][::-1] + lines[:3]:
        if len(line) <= 40:
            m = _PRINTED_PAGE_RE.match(line)
            if m:
                return m.group(1)
    return None


def looks_tabular(text: str) -> bool:
    """Heuristic for BRSR indicator tables: at least five lines with two or more numbers, or
    (PyMuPDF often emits one table cell per line) at least six lines that are only a number
    or a nil marker."""
    lines = [ln.strip() for ln in text.splitlines()]
    multi = sum(1 for ln in lines if len(re.findall(r"\d[\d,.]*", ln)) >= 2)
    single = sum(1 for ln in lines if re.fullmatch(r"[\d,.]+|nil|-|na", ln, re.IGNORECASE))
    return multi >= 5 or single >= 6


def _tables_to_text(tables: list[list[list[str | None]]]) -> str:
    rows: list[str] = []
    for t_index, table in enumerate(tables, start=1):
        rows.append(f"[table {t_index}]")
        for row in table:
            cells = [re.sub(r"\s+", " ", c or "").strip() for c in row]
            if any(cells):
                rows.append(" | ".join(cells))
    return "\n".join(rows)


def extract_pages(
    pdf_path: Path,
    *,
    ocr: OcrFn | None = tesseract_ocr,
    with_tables: bool = True,
    min_chars: int = MIN_TEXT_CHARS,
) -> list[PageText]:
    """Extract every page of ``pdf_path``. OCR only pages with < ``min_chars`` of text.

    If OCR is unavailable the page is kept with empty text and ``ocr_failed=True`` (surfaced,
    never silently dropped). Table extraction failures are logged and skipped.
    """
    pages: list[PageText] = []
    with fitz.open(pdf_path) as doc:
        for index, page in enumerate(doc):
            text = page.get_text("text") or ""
            pt = PageText(number=index + 1, text=text)
            if len(text.strip()) < min_chars and ocr is not None:
                try:
                    pt.text = ocr(page)
                    pt.ocr = True
                except OcrUnavailableError as exc:
                    log.warning("OCR unavailable for page %s of %s: %s", index + 1, pdf_path, exc)
                    pt.ocr_failed = True
            pt.printed_page = detect_printed_page(pt.text)
            pt.tabular = looks_tabular(pt.text)
            pages.append(pt)

    if with_tables and any(p.tabular and not p.ocr for p in pages):
        try:
            import pdfplumber

            with pdfplumber.open(str(pdf_path)) as pdf:
                for pt in pages:
                    if pt.tabular and not pt.ocr:
                        tables = pdf.pages[pt.number - 1].extract_tables()
                        if tables:
                            pt.tables_text = _tables_to_text(tables)
        except Exception as exc:  # pdfplumber raises many types on malformed PDFs
            log.warning("table extraction failed for %s: %s", pdf_path, exc)
    return pages


def filing_cache_dir(cache_root: Path, filing_id: int) -> Path:
    return cache_root / str(filing_id)


def write_cache(cache_root: Path, filing_id: int, file_hash: str, pages: list[PageText]) -> Path:
    """Write page texts and metadata for one filing; returns the filing's cache dir."""
    out = filing_cache_dir(cache_root, filing_id)
    out.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {"file_hash": file_hash, "page_count": len(pages), "pages": {}}
    for pt in pages:
        (out / f"page_{pt.number}.txt").write_text(pt.text, encoding="utf-8")
        tables_file = out / f"page_{pt.number}.tables.txt"
        if pt.tables_text:
            tables_file.write_text(pt.tables_text, encoding="utf-8")
        elif tables_file.exists():
            tables_file.unlink()
        info = asdict(pt)
        info.pop("text")
        info.pop("tables_text")
        info["has_tables"] = bool(pt.tables_text)
        info["chars"] = len(pt.text)
        meta["pages"][str(pt.number)] = info
    (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return out


def read_cache_meta(cache_root: Path, filing_id: int) -> dict[str, Any] | None:
    path = filing_cache_dir(cache_root, filing_id) / "meta.json"
    if not path.exists():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def load_cache(cache_root: Path, filing_id: int) -> dict[int, PageText]:
    """Load cached pages for a filing. Returns {} if the filing was never parsed."""
    meta = read_cache_meta(cache_root, filing_id)
    if meta is None:
        return {}
    base = filing_cache_dir(cache_root, filing_id)
    pages: dict[int, PageText] = {}
    for key, info in meta["pages"].items():
        n = int(key)
        text_file = base / f"page_{n}.txt"
        tables_file = base / f"page_{n}.tables.txt"
        pages[n] = PageText(
            number=n,
            text=text_file.read_text(encoding="utf-8") if text_file.exists() else "",
            ocr=bool(info.get("ocr")),
            ocr_failed=bool(info.get("ocr_failed")),
            printed_page=info.get("printed_page"),
            tabular=bool(info.get("tabular")),
            tables_text=tables_file.read_text(encoding="utf-8") if tables_file.exists() else None,
        )
    return pages


def cache_is_current(cache_root: Path, filing_id: int, file_hash: str) -> bool:
    meta = read_cache_meta(cache_root, filing_id)
    return meta is not None and meta.get("file_hash") == file_hash


def page_texts(pages: dict[int, PageText]) -> dict[int, str]:
    """Map page number → full cached text (page + tables), as used by quote validation."""
    return {n: p.full_text for n, p in pages.items()}
