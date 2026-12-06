"""Rule checks run after extraction (CLAUDE.md 7.5). Pure functions: no DB, no network.

A field is ``validated`` only when every applicable check passes. Fields whose status is not
``found`` carry no value, so there is nothing to validate; they stay ``validated=False`` with a
note, and scoring treats them as missing (never as zero).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from decimal import Decimal

from radar.evidence import FieldEvidence
from radar.extract.fields import FIELDS_BY_NAME
from radar.extract.units import extract_numbers, parse_number

MAX_QUOTE_CHARS = 300
MAX_FACILITY_COUNT = 1_000_000
NUMERIC_FAMILIES = {"energy", "emissions", "water", "waste", "count", "as_disclosed"}


@dataclass
class ValidationOutcome:
    validated: bool
    notes: list[str] = field(default_factory=list)

    def fail(self, note: str) -> None:
        self.validated = False
        self.notes.append(note)


def normalize_for_match(text: str) -> str:
    """NFKC (fixes ligatures like 'ﬁ'), unify quotes/dashes, lowercase, collapse whitespace.

    Table-cell separators ('|') count as whitespace: PDF text puts each cell on its own line
    while a quote of a table row naturally joins the cells, and the separator is layout, not
    content. Every character of every cell must still match in order.
    """
    text = unicodedata.normalize("NFKC", text)
    text = (
        text.replace("‘", "'")
        .replace("’", "'")
        .replace("“", '"')
        .replace("”", '"')
        .replace("–", "-")
        .replace("—", "-")
        .replace("­", "")
        .replace("|", " ")
    )
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_on_page(quote: str, page_text: str) -> bool:
    """True if ``quote`` appears verbatim (modulo whitespace/case/ligatures) in ``page_text``."""
    q = normalize_for_match(quote)
    if not q:
        return False
    return q in normalize_for_match(page_text)


def value_in_quote(value: str, quote: str) -> bool:
    """True if the number written in ``value`` also appears in ``quote``.

    Compares the first number in ``value`` (commas stripped, no multiplier) with every number
    in the quote. "Nil" is matched by the word itself.
    """
    value_numbers = extract_numbers(value)
    if not value_numbers:
        if parse_number(value) == 0:
            return re.search(r"\b(nil|zero|0)\b", quote.lower()) is not None
        return False
    target = value_numbers[0]
    return any(n == target for n in extract_numbers(quote))


def validate_field(
    ev: FieldEvidence,
    page_texts: dict[int, str],
) -> ValidationOutcome:
    """Run the single-field checks on ``ev`` against the cached text of its pages.

    ``page_texts`` maps 1-based page number to all cached text for that page (page text plus
    any extracted table text). Returns the outcome; never raises for bad data.
    """
    out = ValidationOutcome(validated=True)
    if ev.status != "found":
        out.validated = False
        out.notes.append(f"no value to validate (status={ev.status})")
        return out

    spec = FIELDS_BY_NAME.get(ev.field_name)
    if spec is None:
        out.fail(f"unknown field {ev.field_name}")
        return out

    if not ev.quote:
        out.fail("missing quote")
    elif len(ev.quote) > MAX_QUOTE_CHARS:
        out.fail(f"quote longer than {MAX_QUOTE_CHARS} chars")
    if ev.page is None:
        out.fail("missing page")
    elif ev.page not in page_texts:
        out.fail(f"page {ev.page} not in text cache")
    elif ev.quote and not quote_on_page(ev.quote, page_texts[ev.page]):
        out.fail("quote not found on page")

    if spec.family in NUMERIC_FAMILIES:
        if not ev.value:
            out.fail("missing value")
        else:
            if ev.quote and not value_in_quote(ev.value, ev.quote):
                out.fail("numeric value not in quote")
            if ev.value_numeric is None:
                if spec.family == "count":
                    out.fail("not a non-negative integer count")
                else:
                    out.fail("unit_unclear: unit not recognized")
            elif ev.value_numeric < 0:
                out.fail("negative value")
            elif spec.family == "count" and ev.value_numeric > MAX_FACILITY_COUNT:
                out.fail("facility count out of range")
    elif not ev.value:
        out.fail("missing value")
    return out


def cross_field_checks(evidence: dict[str, FieldEvidence]) -> dict[str, list[str]]:
    """Cross-field rules. Returns ``{field_name: [failure notes]}`` for fields that fail.

    - renewable energy must not exceed total energy (renewable fails);
    - plants + offices, and national + international, must equal the total locations count
      when all are present (the total fails; the parts keep their own validation).
    """
    failures: dict[str, list[str]] = {}

    def num(name: str) -> Decimal | None:
        ev = evidence.get(name)
        return ev.value_numeric if ev is not None and ev.found else None

    total, renewable = num("total_energy_consumption"), num("renewable_energy_consumption")
    if total is not None and renewable is not None and renewable > total:
        failures.setdefault("renewable_energy_consumption", []).append(
            "renewable energy exceeds total energy"
        )

    t, p, o = (
        num("facility_count_total"),
        num("facility_count_plants"),
        num("facility_count_offices"),
    )
    if t is not None and p is not None and o is not None and p + o != t:
        failures.setdefault("facility_count_total", []).append(
            f"plants ({p}) + offices ({o}) = {p + o} != total ({t})"
        )
    nat, intl = num("facility_count_national"), num("facility_count_international")
    if t is not None and nat is not None and intl is not None and nat + intl != t:
        failures.setdefault("facility_count_total", []).append(
            f"national ({nat}) + international ({intl}) = {nat + intl} != total ({t})"
        )
    return failures


def validate_all(
    evidence: dict[str, FieldEvidence],
    page_texts: dict[int, str],
) -> dict[str, FieldEvidence]:
    """Validate every field of one filing; return copies with ``validated``/notes set."""
    cross = cross_field_checks(evidence)
    result: dict[str, FieldEvidence] = {}
    for name, ev in evidence.items():
        outcome = validate_field(ev, page_texts)
        for note in cross.get(name, []):
            outcome.fail(note)
        result[name] = replace(
            ev,
            validated=outcome.validated,
            validation_notes="; ".join(outcome.notes) if outcome.notes else None,
        )
    return result
