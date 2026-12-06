"""Run one field-group extraction for one filing (CLAUDE.md 7.4).

Flow: candidate pages → prompt (versioned file) → ``generate_json`` (cached by file hash,
group, prompt version, page-selection version and pages) → map items to fields → normalize
units in code. Never computes or estimates a value; missing fields become ``not_found``.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from radar.evidence import FieldEvidence
from radar.extract.fields import FieldSpec, fields_in_group
from radar.extract.schemas import ExtractedItem, GroupExtraction
from radar.extract.units import normalize
from radar.llm.client import LLMClient
from radar.parse.candidates import PAGE_SELECTION_VERSION, select_candidate_pages
from radar.parse.pdf import PageText

log = logging.getLogger(__name__)

_FY_RE = re.compile(r"(20\d\d)\s*[-–/]\s*(\d{2,4})")


@dataclass
class GroupResult:
    group: str
    pages_sent: list[int]
    fields: list[FieldEvidence] = field(default_factory=list)
    llm_called: bool = False


def prompt_path(prompts_dir: Path, group: str, version: str) -> Path:
    return prompts_dir / f"extract_{group}_{version}.md"


def load_prompt(prompts_dir: Path, group: str, version: str) -> str:
    """Load ``prompts/extract_{group}_{version}.md``; raises FileNotFoundError if absent."""
    path = prompt_path(prompts_dir, group, version)
    if not path.exists():
        raise FileNotFoundError(f"prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def _fields_block(specs: list[FieldSpec]) -> str:
    return "\n".join(f"- {s.name} ({s.kind}): {s.description}" for s in specs)


def build_context(pages: dict[int, PageText], numbers: list[int]) -> str:
    """Render the supplied pages for the prompt, each headed with its 1-based PDF page."""
    parts: list[str] = []
    for n in numbers:
        p = pages[n]
        parts.append(f"=== PAGE {n} ===\n{p.text.strip()}")
        if p.tables_text:
            parts.append(f"--- PAGE {n} TABLES (cell text, ' | ' separated) ---\n{p.tables_text}")
    return "\n\n".join(parts)


def render_prompt(template: str, specs: list[FieldSpec], fiscal_year: str, context: str) -> str:
    return (
        template.replace("{{FIELDS}}", _fields_block(specs))
        .replace("{{FISCAL_YEAR}}", fiscal_year)
        .replace("{{PAGES}}", context)
    )


def fiscal_year_conflict(filing_fy: str, model_fy: str | None) -> bool:
    """True only when both name an explicit 'YYYY-YY' year and the start years differ."""
    if not model_fy:
        return False
    a, b = _FY_RE.search(filing_fy), _FY_RE.search(model_fy)
    return bool(a and b and a.group(1) != b.group(1))


def _to_evidence(spec: FieldSpec, item: ExtractedItem, filing_fy: str) -> FieldEvidence:
    status = item.status
    notes: list[str] = []
    value_numeric: Decimal | None = None
    unit = item.unit
    if status in ("found", "ambiguous") and item.value:
        norm = normalize(item.value, item.unit, spec.family)
        value_numeric = norm.value
        if norm.unit is not None:
            unit = norm.unit
        if norm.note:
            notes.append(norm.note)
    if status == "found" and fiscal_year_conflict(filing_fy, item.fiscal_year):
        status = "ambiguous"
        notes.append(f"wrong_year: model reported {item.fiscal_year}, filing is {filing_fy}")
    if status != "found" and item.reason:
        notes.append(f"reason: {item.reason}")
    return FieldEvidence(
        field_name=spec.name,
        status=status,
        value=item.value if status in ("found", "ambiguous") else None,
        value_numeric=value_numeric,
        unit=unit if status in ("found", "ambiguous") else None,
        page=item.page,
        quote=item.quote,
        confidence=Decimal(str(item.confidence)),
        validation_notes="; ".join(notes) or None,
    )


def map_items(
    specs: list[FieldSpec], items: list[ExtractedItem], filing_fy: str
) -> list[FieldEvidence]:
    """Map LLM items onto the group's fields. Unknown names are ignored; missing → not_found;
    duplicates with different values → ambiguous."""
    by_name: dict[str, list[ExtractedItem]] = {}
    known = {s.name for s in specs}
    for item in items:
        if item.field_name in known:
            by_name.setdefault(item.field_name, []).append(item)
        else:
            log.info("ignoring unknown field from LLM: %s", item.field_name)
    out: list[FieldEvidence] = []
    for spec in specs:
        candidates = by_name.get(spec.name, [])
        if not candidates:
            out.append(
                FieldEvidence(
                    spec.name, "not_found", validation_notes="model returned no item for this field"
                )
            )
            continue
        ev = _to_evidence(spec, candidates[0], filing_fy)
        found_values = {(c.value or "").strip().lower() for c in candidates if c.status == "found"}
        if len(found_values) > 1:
            ev = FieldEvidence(
                spec.name,
                "ambiguous",
                value=ev.value,
                value_numeric=ev.value_numeric,
                unit=ev.unit,
                page=ev.page,
                quote=ev.quote,
                confidence=ev.confidence,
                validation_notes="conflicting values returned for the same field",
            )
        out.append(ev)
    return out


def extraction_cache_key(
    file_hash: str, group: str, prompt_version: str, pages: list[int], prompt_text: str
) -> str:
    """Cache identity: (file_hash, group, prompt_version, model) per CLAUDE.md 7.4, plus the
    page-selection version, the pages sent and the prompt file hash so edits never reuse
    stale answers. The client adds provider, model and schema."""
    prompt_hash = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()[:16]
    pages_s = ",".join(map(str, pages))
    return f"{file_hash}|{group}|{prompt_version}|{PAGE_SELECTION_VERSION}|{pages_s}|{prompt_hash}"


def extract_group(
    *,
    group: str,
    pages: dict[int, PageText],
    llm: LLMClient | None,
    template: str,
    prompt_version: str,
    file_hash: str,
    fiscal_year: str,
    dry_run: bool = False,
) -> GroupResult:
    """Extract one field group. With ``dry_run`` (or no candidate pages) no LLM call is made.

    Raises the LLM client's errors (QuotaExceededError, InvalidLLMOutputError...) unchanged so
    the caller can stop cleanly and record progress.
    """
    specs = fields_in_group(group)
    candidate = select_candidate_pages({n: p.full_text for n, p in pages.items()}, group)
    result = GroupResult(group=group, pages_sent=candidate)
    if not candidate:
        result.fields = [
            FieldEvidence(s.name, "not_found", validation_notes="no candidate pages matched")
            for s in specs
        ]
        return result
    if dry_run or llm is None:
        return result
    template_rendered = render_prompt(template, specs, fiscal_year, build_context(pages, candidate))
    parsed = llm.generate_json(
        template_rendered,
        GroupExtraction,
        temperature=0.0,
        cache_key=extraction_cache_key(file_hash, group, prompt_version, candidate, template),
    )
    result.llm_called = True
    result.fields = map_items(specs, parsed.items, fiscal_year)
    return result
