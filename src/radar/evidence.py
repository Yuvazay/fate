"""Plain data classes shared by validation, scoring, briefs and the dashboard.

Keeping these free of SQLAlchemy lets the scoring and validation code stay pure.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class FieldEvidence:
    """One extracted fact and its evidence (mirrors an ``extracted_fields`` row)."""

    field_name: str
    status: str  # found | not_disclosed | not_found | ambiguous
    value: str | None = None
    value_numeric: Decimal | None = None
    unit: str | None = None
    page: int | None = None
    quote: str | None = None
    validated: bool = False
    id: int | None = None
    confidence: Decimal | None = None
    validation_notes: str | None = None

    @property
    def found(self) -> bool:
        return self.status == "found"


@dataclass(frozen=True)
class SignalRecord:
    """A detected signal as scoring and brief code see it."""

    id: int | None
    signal_type: str
    llm_confidence: Decimal | float | None
    published_at: datetime | None
    detected_at: datetime
    title: str | None = None
    url: str | None = None
    summary: str | None = None
    source: str | None = None


EvidenceMap = dict[str, FieldEvidence]


def parse_bool(value: str | None) -> bool | None:
    """Interpret a yes/no answer as written ("Yes", "Certified", "No"...). None if unclear."""
    if value is None:
        return None
    v = value.strip().lower().rstrip(".")
    if v in {"yes", "true", "y", "certified", "1"}:
        return True
    if v in {"no", "false", "n", "not certified", "0"}:
        return False
    return None
