"""Deterministic brief context (CLAUDE.md 11.1): Python assembles the facts, evidence ids,
pain points (9.2), allowed modules and the signal. The LLM only writes prose from this.

Snapshot lines and pain-point texts are built here, not by the LLM, so every number and page
citation in them is exactly an evidence value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from radar.briefs.validation import AllowedNumbers
from radar.briefs.value_props import CaseStudy, Module, ValueProps
from radar.evidence import EvidenceMap, FieldEvidence, SignalRecord, parse_bool
from radar.extract.units import extract_numbers, gj_to_gwh, renewable_share_pct
from radar.scoring import config as C
from radar.scoring.fit import _fmt_number, normalize_sector, resolve_facilities

HIGH_ENERGY_GJ = Decimal(180_000)  # >= 50 GWh (the 15-point energy band)
LOW_RENEWABLE_PCT = Decimal(30)
MANY_FACILITIES = 21
# "has not been independently assessed", "no assurance obtained", ...
NEGATED_ASSURANCE = r"\b(not|no|nil|none)\b.{0,40}\b(assur|assess|audit)"


@dataclass
class Fact:
    key: str
    text: str
    pages: list[int]
    evidence_ids: list[int]
    validated: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "text": self.text,
            "pages": self.pages,
            "evidence_ids": self.evidence_ids,
            "validated": self.validated,
        }

    def cite(self) -> str:
        pages = ", ".join(f"p.{p}" for p in self.pages)
        flag = "" if self.validated else " [unvalidated]"
        return f"{self.text} ({pages}){flag}" if pages else f"{self.text}{flag}"


@dataclass
class PainPoint:
    need: str
    text: str
    evidence_ids: list[int]

    def to_json(self) -> dict[str, Any]:
        return {"need": self.need, "text": self.text, "evidence_field_ids": self.evidence_ids}


@dataclass
class BriefContext:
    company_name: str
    fiscal_year: str
    filing_url: str | None
    snapshot: list[Fact]
    pain_points: list[PainPoint]
    modules: list[Module]
    case_study: CaseStudy | None
    signal: SignalRecord | None
    allowed: AllowedNumbers
    evidence_ids: list[int] = field(default_factory=list)

    def facts_for_prompt(self) -> str:
        lines = [f"- {f.cite()}" for f in self.snapshot]
        lines += [f"- Pain point ({p.need}): {p.text}" for p in self.pain_points]
        if self.signal is not None:
            when = self.signal.published_at or self.signal.detected_at
            lines.append(
                f"- Live signal ({self.signal.signal_type}, {when:%d %b %Y}): "
                f"{self.signal.title or ''} — {self.signal.summary or ''}"
            )
        return "\n".join(lines)

    def modules_for_prompt(self) -> str:
        if not self.modules:
            return "(none)"
        return "\n".join(
            f"- {m.name}: " + ("; ".join(m.claims) if m.claims else "(no claims listed)")
            for m in self.modules
        )


def _found(ev: EvidenceMap, name: str) -> FieldEvidence | None:
    e = ev.get(name)
    return e if e is not None and e.found else None


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _ids(*evs: FieldEvidence) -> list[int]:
    return [e.id for e in evs if e.id is not None]


def _pages(*evs: FieldEvidence) -> list[int]:
    return sorted({e.page for e in evs if e.page is not None})


def build_allowed_numbers(
    ev: EvidenceMap, signal: SignalRecord | None, fiscal_year: str
) -> AllowedNumbers:
    allowed = AllowedNumbers()
    for e in ev.values():
        if not e.found:
            continue
        allowed.add_text(e.value)
        allowed.add_text(e.quote)
        if e.value_numeric is not None:
            allowed.plain.append(e.value_numeric)
            if e.unit == "GJ":
                allowed.energy_gj.append(e.value_numeric)
                allowed.plain.append(gj_to_gwh(e.value_numeric))
    count, _used, _ = resolve_facilities(ev)
    if count is not None:
        allowed.plain.append(count)
    total, ren = _found(ev, "total_energy_consumption"), _found(ev, "renewable_energy_consumption")
    share = renewable_share_pct(
        total.value_numeric if total else None, ren.value_numeric if ren else None
    )
    if share is not None:
        allowed.percents.append(share)
    for e in ev.values():  # percentages written in evidence (e.g. "40% renewable by 2030")
        if e.found:
            for text in (e.value, e.quote):
                if text and "%" in text:
                    allowed.percents.extend(extract_numbers(text))
    if signal is not None:
        allowed.add_text(signal.title)
        allowed.add_text(signal.summary)
        when = signal.published_at or signal.detected_at
        allowed.years.append(Decimal(when.year))
        allowed.plain.append(Decimal(when.day))
    allowed.years.extend(extract_numbers(fiscal_year.replace("FY", " ")))
    fy = extract_numbers(fiscal_year.replace("FY", " "))
    if fy:
        allowed.years.append(fy[0] + 1)  # "FY2024-25" → 2025 as well
    return allowed


def build_snapshot(ev: EvidenceMap, universe_sector: str | None) -> list[Fact]:
    facts: list[Fact] = []
    sector = _found(ev, "sector")
    if sector is not None:
        label = normalize_sector(sector.value) or "other"
        facts.append(
            Fact(
                "sector",
                f"Sector: {C.SECTOR_DISPLAY.get(label, label)}",
                _pages(sector),
                _ids(sector),
                sector.validated,
            )
        )
    elif universe_sector:
        label = normalize_sector(universe_sector) or "other"
        facts.append(
            Fact(
                "sector",
                f"Sector: {C.SECTOR_DISPLAY.get(label, label)} "
                "(from universe list, not the filing)",
                [],
                [],
                False,
            )
        )
    else:
        facts.append(Fact("sector", "Sector: not found", [], [], False))

    count, used, how = resolve_facilities(ev)
    if count is not None:
        facts.append(
            Fact(
                "facilities",
                f"{int(count)} facilities ({how})",
                _pages(*used),
                _ids(*used),
                all(u.validated for u in used),
            )
        )
    else:
        facts.append(Fact("facilities", "Facility count: not found", [], [], False))

    energy = _found(ev, "total_energy_consumption")
    if energy is not None and energy.value_numeric is not None:
        gj = energy.value_numeric
        facts.append(
            Fact(
                "energy",
                f"Total energy {_fmt_number(gj_to_gwh(gj))} GWh ({_fmt_number(gj)} GJ)",
                _pages(energy),
                _ids(energy),
                energy.validated,
            )
        )
        ren = _found(ev, "renewable_energy_consumption")
        share = renewable_share_pct(gj, ren.value_numeric if ren else None)
        if share is not None and ren is not None:
            facts.append(
                Fact(
                    "renewable",
                    f"Renewable share {_fmt_number(share)}% " "(derived from two disclosed values)",
                    _pages(energy, ren),
                    _ids(energy, ren),
                    energy.validated and ren.validated,
                )
            )
        else:
            facts.append(Fact("renewable", "Renewable share: not disclosed", [], [], False))
    else:
        facts.append(Fact("energy", "Total energy: not found", [], [], False))

    certs: list[str] = []
    cert_evs: list[FieldEvidence] = []
    for name, display in (
        ("iso_14001", "ISO 14001"),
        ("iso_50001", "ISO 50001"),
        ("iso_45001", "ISO 45001"),
    ):
        e = ev.get(name)
        if e is not None and e.found and parse_bool(e.value) is True:
            certs.append(display)
            cert_evs.append(e)
    green = _found(ev, "green_building_certification")
    if green is not None:
        certs.append(f"green building: {green.value}")
        cert_evs.append(green)
    facts.append(
        Fact(
            "certifications",
            "Certifications: " + (", ".join(certs) if certs else "none found in the filing"),
            _pages(*cert_evs),
            _ids(*cert_evs),
            all(e.validated for e in cert_evs),
        )
    )
    return facts


def map_pain_points(ev: EvidenceMap) -> list[PainPoint]:
    """CLAUDE.md 9.2 gap → need rules."""
    points: list[PainPoint] = []
    energy = _found(ev, "total_energy_consumption")
    ren = _found(ev, "renewable_energy_consumption")
    if (
        energy is not None
        and energy.value_numeric is not None
        and energy.value_numeric >= HIGH_ENERGY_GJ
    ):
        share = renewable_share_pct(energy.value_numeric, ren.value_numeric if ren else None)
        gwh = _fmt_number(gj_to_gwh(energy.value_numeric))
        if share is None or ren is None:
            points.append(
                PainPoint(
                    "energy_management",
                    f"High energy use ({gwh} GWh) with renewable share not " "disclosed",
                    _ids(energy),
                )
            )
        elif share < LOW_RENEWABLE_PCT:
            points.append(
                PainPoint(
                    "energy_management",
                    f"High energy use ({gwh} GWh) with only " f"{_fmt_number(share)}% renewable",
                    _ids(energy, ren),
                )
            )

    count, used, _ = resolve_facilities(ev)
    iso = ev.get("iso_14001")
    iso_certified = iso is not None and iso.found and parse_bool(iso.value) is True
    green = _found(ev, "green_building_certification")
    if count is not None and count >= MANY_FACILITIES and not iso_certified and green is None:
        points.append(
            PainPoint(
                "maintenance_compliance",
                f"{int(count)} facilities with no ISO 14001 or green-building "
                "certification found in the filing",
                _ids(*used) + ([iso.id] if iso and iso.id else []),
            )
        )

    notes = _found(ev, "data_collection_notes")
    if notes is not None:
        points.append(
            PainPoint(
                "data_collection",
                # Quote the filing's own statement rather than paraphrasing it.
                f'The filing says: "{_clip(notes.value or "", 160)}"',
                _ids(notes),
            )
        )

    assurance = _found(ev, "assurance_status")
    # Defence in depth: "has not been independently assessed" is the absence of assurance.
    negated = assurance is not None and re.search(
        NEGATED_ASSURANCE, assurance.value or "", re.IGNORECASE
    )
    if assurance is not None and not negated:
        points.append(
            PainPoint(
                "audit_trail",
                "BRSR assurance is in place, so operational data needs an " "auditable trail",
                _ids(assurance),
            )
        )
    return points


def build_context(
    *,
    company_name: str,
    fiscal_year: str,
    filing_url: str | None,
    evidence: EvidenceMap,
    signal: SignalRecord | None,
    value_props: ValueProps,
    universe_sector: str | None = None,
) -> BriefContext:
    pains = map_pain_points(evidence)
    needs = {p.need for p in pains}
    snapshot = build_snapshot(evidence, universe_sector)
    ids = sorted(
        {i for f in snapshot for i in f.evidence_ids} | {i for p in pains for i in p.evidence_ids}
    )
    return BriefContext(
        company_name=company_name,
        fiscal_year=fiscal_year,
        filing_url=filing_url,
        snapshot=snapshot,
        pain_points=pains,
        modules=value_props.modules_for(needs),
        case_study=value_props.case_study_for(needs),
        signal=signal,
        allowed=build_allowed_numbers(evidence, signal, fiscal_year),
        evidence_ids=ids,
    )
