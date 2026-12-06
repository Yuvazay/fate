"""Hand-label files (``data/eval/labels/*.json``): schema, loading and DB import.

File format (see data/eval/README.md)::

    {
      "file_hash": "<sha256 of the PDF>",
      "labelled_by": "AB",
      "fields": {
        "total_energy_consumption": {"status": "found", "value": "1,23,456", "unit": "GJ",
                                     "page": 47, "pages": [47, 48],
                                     "prev_year_value": "1,10,000"},
        "iso_50001": {"status": "not_disclosed"}
      },
      "miss_reason_overrides": {"water_withdrawal": "label_error"}
    }
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from radar.db.models import EvalLabel, Filing
from radar.eval.compare import MISS_REASONS, Label, label_numeric
from radar.extract.fields import FIELDS_BY_NAME


class LabelField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["found", "not_disclosed"]
    value: str | None = None
    unit: str | None = None
    page: int | None = Field(default=None, ge=1)
    pages: list[int] = Field(default_factory=list)
    prev_year_value: str | None = None
    notes: str | None = None

    @model_validator(mode="after")
    def _found_needs_value(self) -> LabelField:
        if self.status == "found" and (self.value is None or self.page is None):
            raise ValueError("a 'found' label needs value and page")
        return self


class LabelFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_hash: str = Field(min_length=64, max_length=64)
    labelled_by: str
    fields: dict[str, LabelField]
    miss_reason_overrides: dict[str, str] = Field(default_factory=dict)

    @field_validator("fields")
    @classmethod
    def _known_fields(cls, v: dict[str, LabelField]) -> dict[str, LabelField]:
        unknown = sorted(set(v) - set(FIELDS_BY_NAME))
        if unknown:
            raise ValueError(f"unknown fields: {unknown}")
        return v

    @field_validator("miss_reason_overrides")
    @classmethod
    def _known_reasons(cls, v: dict[str, str]) -> dict[str, str]:
        bad = {k: r for k, r in v.items() if r not in MISS_REASONS}
        if bad:
            raise ValueError(f"unknown miss reasons {bad}; allowed: {MISS_REASONS}")
        return v

    def to_labels(self) -> list[Label]:
        return [
            Label(
                field_name=name,
                status=f.status,
                value=f.value,
                unit=f.unit,
                page=f.page,
                pages=tuple(f.pages),
                prev_year_value=f.prev_year_value,
                reason_override=self.miss_reason_overrides.get(name),
            )
            for name, f in sorted(self.fields.items())
        ]


def load_label_files(directory: Path) -> list[tuple[Path, LabelFile]]:
    """Parse every ``*.json`` in ``directory``. Raises ValueError naming the bad file."""
    out: list[tuple[Path, LabelFile]] = []
    for path in sorted(directory.glob("*.json")):
        try:
            out.append((path, LabelFile.model_validate(json.loads(path.read_text("utf-8")))))
        except Exception as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
    return out


def import_labels(s: Session, files: list[tuple[Path, LabelFile]]) -> dict[str, int]:
    """Upsert labels into ``eval_labels``. Files whose PDF hash is not ingested are skipped."""
    summary = {"files": 0, "labels": 0, "skipped_files": 0}
    for _path, lf in files:
        filing = s.scalars(select(Filing).where(Filing.file_hash == lf.file_hash)).first()
        if filing is None:
            summary["skipped_files"] += 1
            continue
        summary["files"] += 1
        for label, (name, f) in zip(lf.to_labels(), sorted(lf.fields.items()), strict=True):
            prev = None
            if f.prev_year_value is not None:
                prev = label_numeric(Label(name, "found", f.prev_year_value, f.unit))
            values = {
                "filing_id": filing.id,
                "field_name": name,
                "true_value": f.value,
                "true_numeric": label_numeric(label),
                "true_unit": f.unit,
                "true_status": f.status,
                "true_page": f.page,
                "true_pages": f.pages or None,
                "prev_year_value": prev,
                "notes": f.notes,
                "labelled_by": lf.labelled_by,
            }
            stmt = insert(EvalLabel).values(**values)
            stmt = stmt.on_conflict_do_update(
                index_elements=["filing_id", "field_name"],
                set_={k: stmt.excluded[k] for k in values if k not in ("filing_id", "field_name")},
            )
            s.execute(stmt)
            summary["labels"] += 1
    return summary
