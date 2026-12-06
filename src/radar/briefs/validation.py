"""Brief and draft validators (CLAUDE.md 11.2). Pure functions.

Number matching: every number written in the text must match a value in the account's
evidence (extracted fields, their quotes, code-derived values such as renewable share and
GWh display) or the live signal, *unit included*. A number written with an energy unit is
converted to GJ and compared with energy values; a percentage is compared with percentages;
a bare number is compared with any allowed number. Rounding is accepted to the precision
written ("41 GWh" matches 41.3 GWh; "41.0 GWh" does not match 41.3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from radar.extract.units import _MULTIPLIER_WORDS, extract_numbers, unit_factor

MAX_DRAFT_WORDS = 99  # "under 100 words"
MAX_SUBJECT_CHARS = 90

# Standards and names that contain digits but are not quantities.
_NON_QUANTITY_RE = re.compile(
    r"\b(ISO\s*\d{4,5}(?::\d{4})?|Scope\s*[123]|SDG\s*\d+|Principle\s*\d+|COP\s*\d+|"
    r"BRSR\s*Core|24\s*/\s*7|24x7|IoT|4G|5G|Industry\s*4\.0|Q[1-4])\b",
    re.IGNORECASE,
)
_NUM_UNIT_RE = re.compile(
    r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)"
    r"(?:\s*(%|percent\b|per cent\b))?"
    r"(?:\s+(lakh|lakhs|lac|crore|crores|cr|million|mn|billion|bn|thousand)\b)?"
    r"(?:\s*(gwh|mwh|kwh|twh|gj|tj|mj|pj|gigajoules?|terajoules?)\b)?",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(
    r"(\[[^\]]*\]|\{[^}]*\}|<[^>]+>|\bTODO\b|\bTBD\b|\bXXX\b|lorem ipsum|\binsert\b)",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_HYPE = (
    "guarantee",
    "guaranteed",
    "revolutionary",
    "best-in-class",
    "best in class",
    "world-class",
    "world class",
    "industry-leading",
    "industry leading",
    "game-changing",
    "game changer",
    "unmatched",
    "cutting-edge",
    "#1",
    "number one",
    "100%",
    "risk-free",
    "skyrocket",
)
_GREETING_RE = re.compile(r"^(hi|hello|dear|hey|good (morning|afternoon|evening))\b", re.I)
_SIGNOFF_RE = re.compile(
    r"^(best|regards|best regards|kind regards|warm regards|thanks|thank you|cheers|sincerely)"
    r"\b[,!.]?\s*$",
    re.IGNORECASE,
)
# Same-line spaces only, so "Facilio\nBest regards" is not read as a product name.
_MODULE_MENTION_RE = re.compile(
    r"\bFacilio(?:'s|’s)?[ \t]+((?:[A-Z][\w&+-]*)(?:[ \t]+[A-Z][\w&+-]*)*)"
)
_CAP_MODULE_RE = re.compile(
    r"\b((?:[A-Z][\w&+-]*[ \t]+){0,3}[A-Z][\w&+-]*)[ \t]+([Mm]odule|[Ss]uite)\b"
)
MAX_SIGNATURE_LINES = 3
MAX_SIGNATURE_LINE_WORDS = 6


@dataclass
class AllowedNumbers:
    """Numbers a brief or draft may state for one account."""

    energy_gj: list[Decimal] = field(default_factory=list)
    percents: list[Decimal] = field(default_factory=list)
    plain: list[Decimal] = field(default_factory=list)
    years: list[Decimal] = field(default_factory=list)

    def add_text(self, text: str | None) -> None:
        """Every number written in an evidence text (value, quote, signal title) is allowed."""
        if text:
            self.plain.extend(extract_numbers(_NON_QUANTITY_RE.sub(" ", text)))


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    matched_numbers: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _decimals(s: str) -> int:
    return len(s.split(".", 1)[1]) if "." in s else 0


def _close(x: Decimal, candidates: list[Decimal], half_step: Decimal) -> bool:
    """True if ``x`` is some candidate rounded to the precision it was written with.

    ``half_step`` is half a unit in the last written digit, so "41" accepts 40.5–41.5 and
    "41.0" accepts 40.95–41.05. There is deliberately no relative tolerance on top: a figure
    written more precisely than the evidence supports is not backed by it.
    """
    return any(abs(x - c) <= half_step for c in candidates)


def check_numbers(text: str, allowed: AllowedNumbers) -> ValidationReport:
    """Check every number in ``text`` against ``allowed``; unmatched numbers are errors."""
    report = ValidationReport()
    cleaned = _NON_QUANTITY_RE.sub(" ", text)
    for m in _NUM_UNIT_RE.finditer(cleaned):
        raw, pct, mult, energy_unit = m.group(1), m.group(2), m.group(3), m.group(4)
        written = raw.rstrip(",")
        try:
            value = Decimal(written.replace(",", ""))
        except ArithmeticError:  # pragma: no cover
            continue
        half_step = Decimal("0.5") * Decimal(10) ** -_decimals(written)
        factor = _MULTIPLIER_WORDS.get(mult.lower(), Decimal(1)) if mult else Decimal(1)
        value *= factor
        half_step *= factor
        label = m.group(0).strip()
        if energy_unit:
            uf = unit_factor(energy_unit, "energy")
            ok = uf is not None and _close(value * uf, allowed.energy_gj, half_step * uf)
        elif pct:
            ok = _close(value, allowed.percents, half_step)
        else:
            ok = _close(value, allowed.plain + allowed.years, half_step)
        if ok:
            report.matched_numbers.append(label)
        else:
            report.errors.append(f"number not backed by evidence: {label!r}")
    return report


def check_placeholders(text: str) -> list[str]:
    return [f"placeholder text: {m.group(0)!r}" for m in _PLACEHOLDER_RE.finditer(text)]


def check_emails(text: str) -> list[str]:
    return [f"email address in text: {m.group(0)!r}" for m in _EMAIL_RE.finditer(text)]


def check_hype(text: str) -> list[str]:
    lowered = text.lower()
    return [f"exaggerated claim: {h!r}" for h in _HYPE if h in lowered]


def check_module_mentions(text: str, approved: list[str]) -> list[str]:
    """Any 'Facilio <Capitalized Name>' or '<Name> module' must be an approved module."""
    approved_l = [a.lower() for a in approved]
    errors: list[str] = []
    mentions = [m.group(1) for m in _MODULE_MENTION_RE.finditer(text)]
    mentions += [m.group(1) for m in _CAP_MODULE_RE.finditer(text)]
    for mention in mentions:
        ml = mention.lower().strip()
        # "Our Energy Analytics module" is fine; "Our Twin Module" is not.
        if not any(a in ml or ml in a for a in approved_l):
            errors.append(f"module or product not in approved list: {mention!r}")
    return errors


def draft_body_words(body: str) -> int:
    """Word count excluding a greeting line and the sign-off block.

    The sign-off block is the sign-off line plus at most MAX_SIGNATURE_LINES short lines
    (a name and title). Anything longer after the sign-off is counted, so text cannot be
    hidden below "Best regards," to get around the limit.
    """
    lines = [ln.strip() for ln in body.strip().splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    if lines and _GREETING_RE.match(lines[0]) and len(lines[0].split()) <= 6:
        lines.pop(0)
    for i, ln in enumerate(lines):
        if _SIGNOFF_RE.match(ln):
            tail = [t for t in lines[i + 1 :] if t]
            short_signature = len(tail) <= MAX_SIGNATURE_LINES and all(
                len(t.split()) <= MAX_SIGNATURE_LINE_WORDS for t in tail
            )
            lines = lines[:i] if short_signature else lines[:i] + tail
            break
    return len(re.findall(r"\b[\w'’-]+\b", " ".join(lines)))


def validate_brief_text(
    opening_line: str,
    questions: list[str],
    modules: list[str],
    approved_modules: list[str],
    allowed: AllowedNumbers,
) -> ValidationReport:
    report = ValidationReport()
    if not (3 <= len(questions) <= 4):
        report.errors.append(f"need 3 or 4 discovery questions, got {len(questions)}")
    for m in modules:
        if m not in approved_modules:
            report.errors.append(f"module not in approved list: {m!r}")
    text = "\n".join([opening_line, *questions])
    nums = check_numbers(text, allowed)
    report.errors += nums.errors
    report.matched_numbers = nums.matched_numbers
    report.errors += check_placeholders(text)
    report.errors += check_emails(text)
    report.errors += check_hype(text)
    report.errors += check_module_mentions(text, approved_modules)
    return report


def validate_draft(
    subject: str,
    body: str,
    approved_modules: list[str],
    allowed: AllowedNumbers,
) -> ValidationReport:
    report = ValidationReport()
    if not subject.strip():
        report.errors.append("empty subject")
    if len(subject) > MAX_SUBJECT_CHARS:
        report.errors.append(f"subject longer than {MAX_SUBJECT_CHARS} characters")
    words = draft_body_words(body)
    if words > MAX_DRAFT_WORDS:
        report.errors.append(f"draft body has {words} words; must be under 100")
    asks = body.count("?")
    if asks != 1:
        report.errors.append(f"draft must contain exactly one clear ask (one '?'), found {asks}")
    text = f"{subject}\n{body}"
    nums = check_numbers(text, allowed)
    report.errors += nums.errors
    report.matched_numbers = nums.matched_numbers
    data_points = [
        n
        for n in nums.matched_numbers
        if not _close(
            Decimal(re.sub(r"[^\d.]", "", n.split()[0]) or "0"), allowed.years, Decimal("0.5")
        )
    ]
    if not data_points:
        report.errors.append("draft must reference at least one real data point")
    report.errors += check_placeholders(text)
    report.errors += check_emails(text)
    report.errors += check_hype(text)
    report.errors += check_module_mentions(text, approved_modules)
    return report
