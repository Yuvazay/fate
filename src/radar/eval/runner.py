"""``radar eval run``: compare stored extractions with hand labels and report per field."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from radar.db.models import ExtractedField, Filing
from radar.db.repo import load_evidence
from radar.eval.compare import (
    DEFAULT_TOLERANCE,
    CompareContext,
    Comparison,
    FieldAccuracy,
    aggregate,
    compare_field,
)
from radar.eval.labels import LabelFile
from radar.extract.fields import FIELDS_BY_NAME
from radar.parse.candidates import PAGE_SELECTION_VERSION, select_candidate_pages
from radar.parse.pdf import load_cache


@dataclass
class EvalReport:
    prompt_version: str
    models: list[str]
    page_selection_version: str
    label_set_hash: str
    n_docs: int
    comparisons: list[Comparison] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)

    @property
    def per_field(self) -> dict[str, FieldAccuracy]:
        return aggregate(self.comparisons)

    @property
    def overall(self) -> float | None:
        if not self.comparisons:
            return None
        return round(100.0 * sum(c.correct for c in self.comparisons) / len(self.comparisons), 1)

    def misses(self) -> list[Comparison]:
        return [c for c in self.comparisons if not c.correct]

    def miss_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for c in self.misses():
            counts[c.miss_reason or "unknown"] = counts.get(c.miss_reason or "unknown", 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    def to_json(self) -> dict[str, Any]:
        return {
            "prompt_version": self.prompt_version,
            "models": self.models,
            "page_selection_version": self.page_selection_version,
            "label_set_hash": self.label_set_hash,
            "n_docs": self.n_docs,
            "overall": self.overall,
            "per_field": {
                k: {
                    "n": v.n,
                    "accuracy": v.accuracy,
                    "status_accuracy": v.status_accuracy,
                    "value_accuracy": v.value_accuracy,
                    "page_accuracy": v.page_accuracy,
                }
                for k, v in sorted(self.per_field.items())
            },
            "miss_counts": self.miss_counts(),
            "misses": [asdict(c) for c in self.misses()],
            "skipped_files": self.skipped_files,
        }


def label_set_hash(files: list[tuple[Path, LabelFile]]) -> str:
    h = hashlib.sha256()
    for _p, lf in sorted(files, key=lambda x: x[1].file_hash):
        h.update(lf.model_dump_json().encode())
    return h.hexdigest()[:12]


def run_eval(
    s: Session,
    files: list[tuple[Path, LabelFile]],
    *,
    prompt_version: str,
    text_cache_root: Path,
    tolerance: Decimal = DEFAULT_TOLERANCE,
    fields: set[str] | None = None,
) -> EvalReport:
    """Compare every labelled field of every labelled filing for ``prompt_version``."""
    report = EvalReport(
        prompt_version=prompt_version,
        models=[],
        page_selection_version=PAGE_SELECTION_VERSION,
        label_set_hash=label_set_hash(files),
        n_docs=0,
    )
    models: set[str] = set()
    for path, lf in files:
        filing = s.scalars(select(Filing).where(Filing.file_hash == lf.file_hash)).first()
        if filing is None:
            report.skipped_files.append(f"{path.name}: filing not ingested")
            continue
        report.n_docs += 1
        evidence = load_evidence(s, filing.id, prompt_version)
        models.update(
            s.scalars(
                select(ExtractedField.model).where(
                    ExtractedField.filing_id == filing.id,
                    ExtractedField.prompt_version == prompt_version,
                )
            ).all()
        )
        pages = load_cache(text_cache_root, filing.id)
        page_text = {n: p.full_text for n, p in pages.items()}
        ocr_pages = {n for n, p in pages.items() if p.ocr or p.ocr_failed}
        for label in lf.to_labels():
            if fields and label.field_name not in fields:
                continue
            group = FIELDS_BY_NAME[label.field_name].group
            ctx = CompareContext(
                pages_sent=select_candidate_pages(page_text, group) if page_text else None,
                ocr_pages=ocr_pages,
            )
            report.comparisons.append(
                compare_field(label, evidence.get(label.field_name), ctx, tolerance)
            )
    report.models = sorted(models)
    return report


def _fmt(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.1f}%"


def format_report(report: EvalReport, previous: dict[str, Any] | None = None) -> str:
    """Plain-text per-field table, miss reasons and every miss."""
    prev_fields = (previous or {}).get("per_field", {})
    lines = [
        f"prompt_version={report.prompt_version} models={','.join(report.models) or '-'} "
        f"page_selection={report.page_selection_version} labels={report.label_set_hash} "
        f"docs={report.n_docs}",
        f"overall: {_fmt(report.overall)}"
        + (f" (prev {_fmt(previous.get('overall'))})" if previous else ""),
        "",
        f"{'field':34} {'n':>3} {'correct':>8} {'status':>8} {'value':>8} {'page':>8} {'prev':>8}",
    ]
    for name, fa in sorted(report.per_field.items()):
        prev = prev_fields.get(name, {}).get("accuracy")
        lines.append(
            f"{name:34} {fa.n:>3} {_fmt(fa.accuracy):>8} {_fmt(fa.status_accuracy):>8} "
            f"{_fmt(fa.value_accuracy):>8} {_fmt(fa.page_accuracy):>8} {_fmt(prev):>8}"
        )
    lines += [
        "",
        "miss reasons: "
        + (", ".join(f"{k}={v}" for k, v in report.miss_counts().items()) or "none"),
    ]
    for c in report.misses():
        lines.append(
            f"  MISS {c.field_name}: {c.miss_reason}{' (auto)' if c.reason_auto else ''} - "
            f"label={c.label_value!r} p.{c.label_page} vs extracted={c.extracted_value!r} "
            f"p.{c.extracted_page}; {c.detail}"
        )
    for s in report.skipped_files:
        lines.append(f"  SKIPPED {s}")
    return "\n".join(lines)


def results_dir(data_dir: Path) -> Path:
    return data_dir / "eval" / "results"


def save_results(report: EvalReport, data_dir: Path, now: datetime | None = None) -> Path:
    now = now or datetime.now(UTC)
    out = results_dir(data_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{now:%Y%m%dT%H%M%S}_{report.prompt_version}.json"
    path.write_text(json.dumps(report.to_json(), indent=2, default=str), encoding="utf-8")
    return path


def previous_results(
    data_dir: Path, label_set: str, exclude: Path | None = None
) -> dict[str, Any] | None:
    """Most recent saved result on the same label set (for prev → now comparison)."""
    directory = results_dir(data_dir)
    if not directory.exists():
        return None
    for path in sorted(directory.glob("*.json"), reverse=True):
        if exclude is not None and path == exclude:
            continue
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        if data.get("label_set_hash") == label_set:
            return data
    return None


def log_entry(
    report: EvalReport, description: str, previous: dict[str, Any] | None, decision: str, today: str
) -> str:
    """Markdown entry for docs/eval_log.md in the eval-harness skill's format."""
    prev_fields = (previous or {}).get("per_field", {})
    rows = "\n".join(
        f"| {name} | {fa.n} | {_fmt(prev_fields.get(name, {}).get('accuracy'))} → "
        f"{_fmt(fa.accuracy)} | {_fmt(fa.value_accuracy)} | {_fmt(fa.page_accuracy)} |"
        for name, fa in sorted(report.per_field.items())
    )
    misses = ", ".join(f"{k}: {v}" for k, v in report.miss_counts().items()) or "none"
    prev_overall = _fmt(previous.get("overall")) if previous else "n/a"
    return (
        f"\n## {today}: {description}\n"
        f"- prompt_version {report.prompt_version} / model {', '.join(report.models) or '-'} / "
        f"page selection {report.page_selection_version}\n"
        f"- label set {report.label_set_hash}, {report.n_docs} docs\n"
        f"- overall accuracy: {prev_overall} → {_fmt(report.overall)}\n\n"
        f"| field | n | accuracy (prev → now) | value acc. | page acc. |\n"
        f"|---|---|---|---|---|\n{rows}\n\n"
        f"- top miss reasons: {misses}\n"
        f"- decision: {decision}\n"
    )
