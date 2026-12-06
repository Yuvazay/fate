"""Compare extracted fields with hand labels (CLAUDE.md 7.6). Pure functions.

Matching rules
- status: label "found" vs extracted "found" must agree (anything else means "no value").
- value: numeric/integer within ``tolerance`` (default 1%) after unit normalization; booleans
  exact; free-text fields are not value-scored (``value_match=None``) — their status and page
  are still scored, and the dashboard shows the text for human review.
- page: extracted page equals the labelled page or is in the labelled table spread.
- correct: status, value (where comparable) and page (where labelled) all match.

Every miss gets exactly one reason (eval-harness skill categories). Reasons are assigned by
deterministic heuristics and marked ``auto``; a label file can override them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from radar.evidence import FieldEvidence, parse_bool
from radar.extract.fields import FIELDS_BY_NAME
from radar.extract.units import normalize, parse_number

MISS_REASONS = (
    "wrong_page",
    "ocr",
    "split_table",
    "wrong_year",
    "unit",
    "hallucination",
    "false_null",
    "label_error",
)
DEFAULT_TOLERANCE = Decimal("0.01")
_UNIT_RATIOS = (
    Decimal(1000),
    Decimal("0.001"),
    Decimal("3.6"),
    Decimal(1) / Decimal("3.6"),
    Decimal(3600),
    Decimal(1) / Decimal(3600),
    Decimal("0.0036"),
    Decimal(1) / Decimal("0.0036"),
    Decimal(1000000),
    Decimal("0.000001"),
    Decimal(100000),
    Decimal("0.00001"),
    Decimal(10000000),
    Decimal("0.0000001"),
)


@dataclass(frozen=True)
class Label:
    field_name: str
    status: str  # found | not_disclosed
    value: str | None = None
    unit: str | None = None
    page: int | None = None
    pages: tuple[int, ...] = ()
    prev_year_value: str | None = None
    reason_override: str | None = None


@dataclass
class Comparison:
    field_name: str
    status_match: bool
    value_match: bool | None
    page_match: bool | None
    correct: bool
    miss_reason: str | None = None
    reason_auto: bool = True
    detail: str = ""
    extracted_value: str | None = None
    label_value: str | None = None
    extracted_page: int | None = None
    label_page: int | None = None


@dataclass
class CompareContext:
    """Facts about how the extraction was run, used only to categorize misses."""

    pages_sent: list[int] | None = None
    ocr_pages: set[int] = field(default_factory=set)


def label_numeric(label: Label) -> Decimal | None:
    """Normalized number for numeric fields only; None for text/boolean fields (a year inside
    "net zero by 2040" is not the field's value)."""
    spec = FIELDS_BY_NAME[label.field_name]
    if label.value is None or spec.kind not in ("numeric", "integer"):
        return None
    if spec.family in ("energy", "emissions", "water", "waste", "count"):
        return normalize(label.value, label.unit, spec.family).value
    return parse_number(label.value)


def numbers_close(a: Decimal | None, b: Decimal | None, tolerance: Decimal) -> bool:
    if a is None or b is None:
        return False
    if b == 0:
        return a == 0
    return abs(a - b) <= tolerance * abs(b)


def _is_unit_ratio(a: Decimal, b: Decimal) -> bool:
    if a == 0 or b == 0:
        return False
    ratio = a / b
    return any(abs(ratio - r) <= Decimal("0.01") * r for r in _UNIT_RATIOS)


def _value_match(
    spec_kind: str, label: Label, ev: FieldEvidence | None, tolerance: Decimal
) -> bool | None:
    if label.status != "found":
        return None
    if spec_kind in ("numeric", "integer"):
        if ev is None or ev.status != "found":
            return False
        return numbers_close(ev.value_numeric, label_numeric(label), tolerance)
    if spec_kind == "boolean":
        if ev is None or ev.status != "found":
            return False
        expected = parse_bool(label.value)
        return expected is not None and parse_bool(ev.value) == expected
    return None  # free text: not value-scored


def _page_match(label: Label, ev: FieldEvidence | None) -> bool | None:
    if label.status != "found" or label.page is None:
        return None
    if ev is None or ev.status != "found" or ev.page is None:
        return False
    return ev.page == label.page or ev.page in label.pages


def _categorize(
    label: Label,
    ev: FieldEvidence | None,
    ctx: CompareContext,
    value_match: bool | None,
    page_match: bool | None,
) -> tuple[str, str]:
    notes = (ev.validation_notes or "") if ev else ""
    if label.status == "found" and (ev is None or ev.status != "found"):
        if label.page is not None and label.page in ctx.ocr_pages:
            return "ocr", f"labelled page {label.page} needed OCR (text missing or OCR'd)"
        if (
            label.page is not None
            and ctx.pages_sent is not None
            and label.page not in ctx.pages_sent
        ):
            return "wrong_page", f"labelled page {label.page} not among pages sent {ctx.pages_sent}"
        return (
            "false_null",
            f"value present on p.{label.page} but status {ev.status if ev else 'missing'}",
        )
    if label.status != "found" and ev is not None and ev.status == "found":
        if ev.validated:
            return "label_error", "extracted value passed quote-on-page validation; check the label"
        return "hallucination", "label says not disclosed, extraction returned a value"
    assert ev is not None
    if "quote not found on page" in notes:
        return "hallucination", "quote not found on the stated page"
    if value_match is False:
        expected = label_numeric(label)
        prev = parse_number(label.prev_year_value) if label.prev_year_value else None
        if prev is not None and expected is not None:
            spec = FIELDS_BY_NAME[label.field_name]
            prev_norm = (
                normalize(label.prev_year_value, label.unit, spec.family).value
                if spec.family in ("energy", "emissions", "water", "waste")
                else prev
            )
            if numbers_close(ev.value_numeric, prev_norm, DEFAULT_TOLERANCE):
                return "wrong_year", "extracted value equals the previous-year value"
        if "unit_unclear" in notes or (
            ev.value_numeric is not None
            and expected is not None
            and _is_unit_ratio(ev.value_numeric, expected)
        ):
            return "unit", "value differs from label by a unit factor or unit unclear"
        if ev.page is not None and ev.page in ctx.ocr_pages:
            return "ocr", f"extracted from OCR page {ev.page}"
        return "split_table", "quote is on the page but the row/column read is wrong"
    if page_match is False:
        if ev.page is not None and label.page is not None and abs(ev.page - label.page) == 1:
            return "split_table", "value matched on the adjacent page of a table spread"
        return "wrong_page", f"value matched but cited p.{ev.page}, label p.{label.page}"
    return "false_null", "status mismatch"


def compare_field(
    label: Label,
    ev: FieldEvidence | None,
    ctx: CompareContext | None = None,
    tolerance: Decimal = DEFAULT_TOLERANCE,
) -> Comparison:
    """Compare one label with one extracted field (``None`` if the field was never extracted)."""
    ctx = ctx or CompareContext()
    spec = FIELDS_BY_NAME[label.field_name]
    ext_found = ev is not None and ev.status == "found"
    status_match = (label.status == "found") == ext_found
    value_match = _value_match(spec.kind, label, ev, tolerance)
    page_match = _page_match(label, ev)
    correct = status_match and value_match is not False and page_match is not False
    cmp = Comparison(
        field_name=label.field_name,
        status_match=status_match,
        value_match=value_match,
        page_match=page_match,
        correct=correct,
        extracted_value=ev.value if ev else None,
        label_value=label.value,
        extracted_page=ev.page if ev else None,
        label_page=label.page,
    )
    if not correct:
        if label.reason_override:
            cmp.miss_reason, cmp.reason_auto, cmp.detail = label.reason_override, False, "manual"
        else:
            cmp.miss_reason, cmp.detail = _categorize(label, ev, ctx, value_match, page_match)
    return cmp


@dataclass
class FieldAccuracy:
    field_name: str
    n: int = 0
    correct: int = 0
    status_ok: int = 0
    value_n: int = 0
    value_ok: int = 0
    page_n: int = 0
    page_ok: int = 0

    @staticmethod
    def _pct(a: int, b: int) -> float | None:
        return round(100.0 * a / b, 1) if b else None

    @property
    def accuracy(self) -> float | None:
        return self._pct(self.correct, self.n)

    @property
    def status_accuracy(self) -> float | None:
        return self._pct(self.status_ok, self.n)

    @property
    def value_accuracy(self) -> float | None:
        return self._pct(self.value_ok, self.value_n)

    @property
    def page_accuracy(self) -> float | None:
        return self._pct(self.page_ok, self.page_n)


def aggregate(comparisons: list[Comparison]) -> dict[str, FieldAccuracy]:
    """Per-field accuracy over a list of comparisons."""
    out: dict[str, FieldAccuracy] = {}
    for c in comparisons:
        fa = out.setdefault(c.field_name, FieldAccuracy(c.field_name))
        fa.n += 1
        fa.correct += int(c.correct)
        fa.status_ok += int(c.status_match)
        if c.value_match is not None:
            fa.value_n += 1
            fa.value_ok += int(c.value_match)
        if c.page_match is not None:
            fa.page_n += 1
            fa.page_ok += int(c.page_match)
    return out
