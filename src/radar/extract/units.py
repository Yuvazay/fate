"""Number parsing and unit normalization, done in code (never by the LLM).

Canonical units: energy → GJ, emissions → tCO2e, water → kL, waste → t (metric tonnes).
Indian formats are handled: comma grouping like ``1,23,456`` and the multipliers lakh (1e5)
and crore (1e7). If a unit is missing or not recognized, the normalized value is ``None`` and
the note is ``unit_unclear``; nothing is guessed.

Conventions chosen for Indian disclosures (documented in docs/field_definitions.md):
- ``MT`` means metric tonnes (not mega-tonnes), as used in BRSR tables.
- ``ML`` in a water context means megalitres (1,000 kL), not millilitres.
- "Nil" means zero; "-", "NA", "Not applicable" mean no number.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from radar.extract.fields import UnitFamily

CANONICAL_UNIT: dict[str, str] = {
    "energy": "GJ",
    "emissions": "tCO2e",
    "water": "kL",
    "waste": "t",
}

_MULTIPLIER_WORDS: dict[str, Decimal] = {
    "thousand": Decimal(1000),
    "lakh": Decimal(100000),
    "lakhs": Decimal(100000),
    "lac": Decimal(100000),
    "lacs": Decimal(100000),
    "crore": Decimal(10000000),
    "crores": Decimal(10000000),
    "cr": Decimal(10000000),
    "million": Decimal(1000000),
    "mn": Decimal(1000000),
    "billion": Decimal(1000000000),
    "bn": Decimal(1000000000),
}

_ENERGY: dict[str, Decimal] = {
    "gj": Decimal(1),
    "gigajoule": Decimal(1),
    "gigajoules": Decimal(1),
    "j": Decimal("1e-9"),
    "joule": Decimal("1e-9"),
    "joules": Decimal("1e-9"),
    "kj": Decimal("1e-6"),
    "mj": Decimal("0.001"),
    "megajoule": Decimal("0.001"),
    "megajoules": Decimal("0.001"),
    "tj": Decimal(1000),
    "terajoule": Decimal(1000),
    "terajoules": Decimal(1000),
    "pj": Decimal(1000000),
    "petajoule": Decimal(1000000),
    "petajoules": Decimal(1000000),
    "kwh": Decimal("0.0036"),
    "mwh": Decimal("3.6"),
    "gwh": Decimal(3600),
    "twh": Decimal(3600000),
}

_MASS: dict[str, Decimal] = {
    "t": Decimal(1),
    "tonne": Decimal(1),
    "tonnes": Decimal(1),
    "ton": Decimal(1),
    "tons": Decimal(1),
    "mt": Decimal(1),
    "metrictonne": Decimal(1),
    "metrictonnes": Decimal(1),
    "metricton": Decimal(1),
    "metrictons": Decimal(1),
    "kg": Decimal("0.001"),
    "kgs": Decimal("0.001"),
    "kilogram": Decimal("0.001"),
    "kilograms": Decimal("0.001"),
    "kt": Decimal(1000),
    "kilotonne": Decimal(1000),
    "kilotonnes": Decimal(1000),
    "milliontonnes": Decimal(1000000),
    "millionmetrictonnes": Decimal(1000000),
    "mmt": Decimal(1000000),
}

_WATER: dict[str, Decimal] = {
    "kl": Decimal(1),
    "kilolitre": Decimal(1),
    "kilolitres": Decimal(1),
    "kiloliter": Decimal(1),
    "kiloliters": Decimal(1),
    "m3": Decimal(1),
    "cubicmetre": Decimal(1),
    "cubicmetres": Decimal(1),
    "cubicmeter": Decimal(1),
    "cubicmeters": Decimal(1),
    "cum": Decimal(1),
    "l": Decimal("0.001"),
    "litre": Decimal("0.001"),
    "litres": Decimal("0.001"),
    "liter": Decimal("0.001"),
    "liters": Decimal("0.001"),
    "ml": Decimal(1000),
    "megalitre": Decimal(1000),
    "megalitres": Decimal(1000),
    "megaliter": Decimal(1000),
    "megaliters": Decimal(1000),
    "millionlitres": Decimal(1000),
    "millionliters": Decimal(1000),
    "billionlitres": Decimal(1000000),
    "billionliters": Decimal(1000000),
}

_EMISSION_SUFFIXES = (
    "ofco2equivalent",
    "co2equivalent",
    "co2eq",
    "co2e",
    "co2",
)

# No sign: disclosed quantities are non-negative, and "2023-24" must not yield -24.
_NUMBER_RE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_NIL_WORDS = {"nil", "zero"}
_NO_NUMBER_WORDS = {"-", "–", "—", "na", "n.a.", "n/a", "not applicable", "nan", ""}


@dataclass(frozen=True)
class Normalized:
    """Result of normalization. ``value`` is None when it could not be normalized."""

    value: Decimal | None
    unit: str | None
    note: str | None = None


def _clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return text.replace("₂", "2").replace("³", "3").replace(" ", " ").strip()


def parse_number(text: str | None) -> Decimal | None:
    """Parse the first number in ``text``, applying lakh/crore/million multipliers.

    Returns ``None`` when there is no number. "Nil"/"Zero" parse as 0.
    """
    if text is None:
        return None
    cleaned = _clean_text(text)
    lowered = cleaned.lower().strip()
    if lowered in _NIL_WORDS:
        return Decimal(0)
    if lowered in _NO_NUMBER_WORDS:
        return None
    match = _NUMBER_RE.search(cleaned)
    if not match:
        return None
    raw = match.group(0).replace(",", "")
    try:
        number = Decimal(raw)
    except InvalidOperation:  # pragma: no cover - regex guarantees a valid literal
        return None
    rest = cleaned[match.end() :].strip().lower()
    first_word = re.split(r"[\s(),;]+", rest, maxsplit=1)[0] if rest else ""
    multiplier = _MULTIPLIER_WORDS.get(first_word)
    if multiplier is not None:
        number *= multiplier
    return number


def extract_numbers(text: str) -> list[Decimal]:
    """Return every number written in ``text`` (commas removed, no multipliers applied)."""
    cleaned = _clean_text(text)
    out: list[Decimal] = []
    for match in _NUMBER_RE.finditer(cleaned):
        try:
            out.append(Decimal(match.group(0).replace(",", "")))
        except InvalidOperation:  # pragma: no cover
            continue
    return out


def _unit_key(unit: str) -> str:
    key = _clean_text(unit).lower()
    key = re.sub(r"[\s.\-_()/]+", "", key)
    return key


def unit_factor(unit: str | None, family: str) -> Decimal | None:
    """Return the factor that converts ``unit`` to the canonical unit of ``family``.

    A leading multiplier word is honoured ("lakh kL" → 1e5). Returns None if unrecognized.
    """
    if not unit or family not in CANONICAL_UNIT:
        return None
    cleaned = _clean_text(unit).lower()
    multiplier = Decimal(1)
    parts = cleaned.split(maxsplit=1)
    if len(parts) == 2 and parts[0] in _MULTIPLIER_WORDS:
        multiplier = _MULTIPLIER_WORDS[parts[0]]
        cleaned = parts[1]
    key = _unit_key(cleaned)
    table: dict[str, Decimal]
    if family == "energy":
        table = _ENERGY
    elif family == "water":
        table = _WATER
    else:  # emissions, waste
        table = _MASS
        if family == "emissions":
            for suffix in _EMISSION_SUFFIXES:
                if key.endswith(suffix) and key != suffix:
                    key = key[: -len(suffix)]
                    break
            key = key.removesuffix("of")
    factor = table.get(key)
    return None if factor is None else factor * multiplier


def _split_unit_from_value(value: str) -> str | None:
    """If ``value`` is like "1,23,456 GJ", return the trailing unit text."""
    cleaned = _clean_text(value)
    match = _NUMBER_RE.search(cleaned)
    if not match:
        return None
    rest = cleaned[match.end() :].strip()
    words = rest.split(maxsplit=1)
    if words and words[0].lower() in _MULTIPLIER_WORDS:
        rest = words[1] if len(words) > 1 else ""
    return rest or None


def normalize(value: str | None, unit: str | None, family: UnitFamily) -> Normalized:
    """Normalize an extracted raw ``value`` (+ ``unit`` as written) for a field family."""
    if family == "none":
        return Normalized(None, None)
    number = parse_number(value)
    if number is None:
        return Normalized(None, None, "no_number" if value else None)
    if family == "count":
        if number != number.to_integral_value() or number < 0:
            return Normalized(None, None, "not_a_count")
        return Normalized(number.to_integral_value(), None)
    if family == "as_disclosed":
        return Normalized(number, (unit or "").strip() or None)
    effective_unit = unit if unit and unit.strip() else _split_unit_from_value(value or "")
    factor = unit_factor(effective_unit, family)
    if factor is None:
        return Normalized(None, None, "unit_unclear")
    return Normalized(number * factor, CANONICAL_UNIT[family])


def gj_to_gwh(gj: Decimal) -> Decimal:
    """Convert GJ to GWh (display only)."""
    return gj / Decimal(3600)


def renewable_share_pct(total_gj: Decimal | None, renewable_gj: Decimal | None) -> Decimal | None:
    """Derive the renewable share (%) in code. None if either input is missing or total <= 0."""
    if total_gj is None or renewable_gj is None or total_gj <= 0:
        return None
    return renewable_gj / total_gj * Decimal(100)
