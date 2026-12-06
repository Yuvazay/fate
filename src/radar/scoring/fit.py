"""Fit score (CLAUDE.md 9.1) and reason string (9.5). Pure: evidence in, result out.

Missing fields contribute 0 to their factor and are named in the reason; nothing is guessed.
Found-but-unvalidated fields count at ``UNVALIDATED_WEIGHT`` and are flagged ``[unvalidated]``.
Every number in the reason comes from an extracted_fields row (or a code-derived value of
such rows: GWh display of GJ, renewable share, national + international facility total).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from radar.evidence import EvidenceMap, FieldEvidence, parse_bool
from radar.extract.units import gj_to_gwh, renewable_share_pct
from radar.scoring import config as C


@dataclass
class FactorResult:
    factor: str
    max_points: Decimal
    points: Decimal
    inputs: dict[str, Any] = field(default_factory=dict)
    evidence_ids: list[int] = field(default_factory=list)
    note: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "factor": self.factor,
            "max_points": float(self.max_points),
            "points": float(self.points.quantize(Decimal("0.01"), ROUND_HALF_UP)),
            "inputs": self.inputs,
            "evidence_ids": self.evidence_ids,
            "note": self.note,
        }


@dataclass
class FitResult:
    score: int
    tier: str
    factors: list[FactorResult]
    reason: str
    scoring_version: str = C.SCORING_VERSION

    def breakdown_json(self) -> dict[str, Any]:
        return {
            "scoring_version": self.scoring_version,
            "score": self.score,
            "tier": self.tier,
            "factors": [f.to_json() for f in self.factors],
        }

    def factor(self, name: str) -> FactorResult:
        return next(f for f in self.factors if f.factor == name)


# ---------------------------------------------------------------- helpers ----------------


def _weight(*evs: FieldEvidence) -> Decimal:
    return Decimal(1) if all(e.validated for e in evs) else C.UNVALIDATED_WEIGHT


def _ids(*evs: FieldEvidence) -> list[int]:
    return [e.id for e in evs if e.id is not None]


def _pages(*evs: FieldEvidence) -> str:
    pages = sorted({e.page for e in evs if e.page is not None})
    return ", ".join(f"p.{p}" for p in pages)


def _flag(*evs: FieldEvidence) -> str:
    return "" if all(e.validated for e in evs) else " [unvalidated]"


def _found(ev: EvidenceMap, name: str) -> FieldEvidence | None:
    e = ev.get(name)
    return e if e is not None and e.found else None


def _missing_word(ev: EvidenceMap, name: str) -> str:
    e = ev.get(name)
    return "not disclosed" if e is not None and e.status == "not_disclosed" else "not found"


def _fmt_number(x: Decimal) -> str:
    """Integers ≥ 10 without decimals, else one decimal (two below 1). Half-up rounding.
    Exactly zero is written "0"."""
    if x == 0:
        return "0"
    if x >= 10:
        q = x.quantize(Decimal(1), ROUND_HALF_UP)
        return f"{q:,.0f}"
    if x >= 1:
        return f"{x.quantize(Decimal('0.1'), ROUND_HALF_UP):.1f}"
    return f"{x.quantize(Decimal('0.01'), ROUND_HALF_UP):.2f}"


def normalize_sector(text: str | None) -> str | None:
    """Map a stated business activity to a normalized sector label (or 'other')."""
    if not text:
        return None
    lowered = text.lower()
    for label, keywords in C.SECTOR_KEYWORDS:
        for kw in keywords:
            if re.search(r"(?<![a-z])" + re.escape(kw), lowered):
                return label
    return "other"


def resolve_facilities(ev: EvidenceMap) -> tuple[Decimal | None, list[FieldEvidence], str]:
    """Facility count: stated total, else national + international, else plants + offices.

    Sums are done here, in code, from two stated values; never by the LLM.
    """
    total = _found(ev, "facility_count_total")
    if total is not None and total.value_numeric is not None:
        return total.value_numeric, [total], "stated total"
    nat, intl = _found(ev, "facility_count_national"), _found(ev, "facility_count_international")
    if nat and intl and nat.value_numeric is not None and intl.value_numeric is not None:
        return nat.value_numeric + intl.value_numeric, [nat, intl], "national + international"
    plants, offices = _found(ev, "facility_count_plants"), _found(ev, "facility_count_offices")
    if (
        plants
        and offices
        and plants.value_numeric is not None
        and offices.value_numeric is not None
    ):
        return plants.value_numeric + offices.value_numeric, [plants, offices], "plants + offices"
    return None, [], ""


def _band(value: Decimal, bands: tuple[tuple[Any, Decimal], ...]) -> Decimal:
    for threshold, points in bands:
        if value >= Decimal(threshold):
            return points
    return Decimal(0)


# ---------------------------------------------------------------- factors ----------------


def sector_factor(ev: EvidenceMap, universe_sector: str | None) -> FactorResult:
    f = FactorResult("sector", C.MAX_SECTOR, Decimal(0))
    sector_ev = _found(ev, "sector")
    if sector_ev is not None:
        label = normalize_sector(sector_ev.value)
        weight = _weight(sector_ev)
        f.evidence_ids = _ids(sector_ev)
        f.inputs = {
            "stated": sector_ev.value,
            "normalized": label,
            "source": "filing",
            "validated": sector_ev.validated,
        }
    elif universe_sector:
        label = normalize_sector(universe_sector)
        weight = C.UNVALIDATED_WEIGHT
        f.inputs = {
            "stated": universe_sector,
            "normalized": label,
            "source": "universe list",
            "validated": False,
        }
        f.note = "sector from the owner's universe list, not from the filing"
    else:
        f.note = "sector not found"
        return f
    if label in C.TARGET_SECTORS:
        f.points = C.MAX_SECTOR * weight
    else:
        f.note = f"{label} is not a target sector"
    return f


def facility_factor(ev: EvidenceMap) -> FactorResult:
    f = FactorResult("facility_count", C.MAX_FACILITY, Decimal(0))
    count, used, how = resolve_facilities(ev)
    if count is None:
        f.note = "facility count not found"
        return f
    f.points = _band(count, C.FACILITY_BANDS) * _weight(*used)
    f.inputs = {"count": int(count), "method": how, "validated": all(e.validated for e in used)}
    f.evidence_ids = _ids(*used)
    return f


def energy_factor(ev: EvidenceMap) -> FactorResult:
    f = FactorResult("energy_consumption", C.MAX_ENERGY, Decimal(0))
    e = _found(ev, "total_energy_consumption")
    if e is None or e.value_numeric is None:
        f.note = "energy consumption " + _missing_word(ev, "total_energy_consumption")
        if e is not None:
            f.note = "energy consumption found but unit unclear"
        return f
    f.points = _band(e.value_numeric, C.ENERGY_BANDS_GJ) * _weight(e)
    f.inputs = {"total_gj": str(e.value_numeric), "validated": e.validated}
    f.evidence_ids = _ids(e)
    return f


def cert_gap_factor(ev: EvidenceMap, facility: FactorResult) -> FactorResult:
    """Gap = need: more facilities and fewer certifications → more points.

    Per certification type the gap is 1 when the filing was searched and does not mention it
    (not_found/not_disclosed) or states "No"; 0 when certified; halved when the deciding row
    is unvalidated; 0 (unknown) when the row is missing or ambiguous. The average gap is
    scaled by the facility factor (no facility count → 0 points).
    """
    f = FactorResult("certification_gap", C.MAX_CERT_GAP, Decimal(0))
    gaps: dict[str, float] = {}
    total_gap = Decimal(0)
    for name in C.CERT_FIELDS:
        e = ev.get(name)
        gap: Decimal
        if e is None or e.status == "ambiguous":
            gap = Decimal(0)
        elif e.status in ("not_found", "not_disclosed"):
            gap = Decimal(1)
        else:
            certified = True if name == "green_building_certification" else parse_bool(e.value)
            if certified is None:
                gap = Decimal(0)
            else:
                gap = Decimal(0) if certified else Decimal(1)
                if not e.validated:
                    gap = Decimal("0.5")
            if e.id is not None:
                f.evidence_ids.append(e.id)
        gaps[name] = float(gap)
        total_gap += gap
    scale = facility.points / C.MAX_FACILITY
    f.points = C.MAX_CERT_GAP * (total_gap / Decimal(len(C.CERT_FIELDS))) * scale
    f.inputs = {"gap_by_type": gaps, "facility_scale": float(scale)}
    if scale == 0:
        f.note = "needs a facility count"
    return f


def renewable_gap_factor(ev: EvidenceMap) -> FactorResult:
    f = FactorResult("renewable_gap", C.MAX_RENEWABLE_GAP, Decimal(0))
    total = _found(ev, "total_energy_consumption")
    ren = _found(ev, "renewable_energy_consumption")
    share = renewable_share_pct(
        total.value_numeric if total else None, ren.value_numeric if ren else None
    )
    if share is None or total is None or ren is None:
        f.note = "renewable share " + _missing_word(ev, "renewable_energy_consumption")
        return f
    points = Decimal(0)
    for below, pts in C.RENEWABLE_GAP_BANDS:
        if share < below:
            points = pts
            break
    f.points = points * _weight(total, ren)
    f.inputs = {
        "renewable_share_pct": float(share.quantize(Decimal("0.01"))),
        "derived_in_code": True,
    }
    f.evidence_ids = _ids(total, ren)
    return f


def has_dated_target(text: str | None) -> bool:
    return bool(text and re.search(r"\b20[2-9]\d\b", text))


def targets_factor(ev: EvidenceMap) -> FactorResult:
    f = FactorResult("sustainability_targets", C.MAX_TARGETS, Decimal(0))
    e = _found(ev, "sustainability_targets")
    if e is None:
        f.note = "sustainability targets " + _missing_word(ev, "sustainability_targets")
        return f
    dated = has_dated_target(e.value) or has_dated_target(e.quote)
    f.points = (C.TARGETS_DATED_POINTS if dated else C.TARGETS_UNDATED_POINTS) * _weight(e)
    f.inputs = {"dated": dated}
    f.evidence_ids = _ids(e)
    return f


def geography_factor(ev: EvidenceMap) -> FactorResult:
    f = FactorResult("geography", C.MAX_GEOGRAPHY, Decimal(0))
    e = _found(ev, "states_countries_of_operation")
    if e is None:
        f.note = "geography " + _missing_word(ev, "states_countries_of_operation")
        return f
    text = f"{e.value or ''} {e.quote or ''}".lower()
    served = any(
        re.search(r"(?<![a-z])" + re.escape(t) + r"(?![a-z])", text) for t in C.SERVED_REGION_TERMS
    )
    f.points = C.MAX_GEOGRAPHY * _weight(e) if served else Decimal(0)
    f.inputs = {"served_region": served}
    f.evidence_ids = _ids(e)
    return f


def completeness_factor(ev: EvidenceMap) -> FactorResult:
    f = FactorResult("data_completeness", C.MAX_COMPLETENESS, Decimal(0))
    credit = Decimal(0)
    status: dict[str, str] = {}
    for name in C.COMPLETENESS_FIELDS:
        e = ev.get(name)
        if name == "facility_count_total" and (e is None or not e.found):
            count, used, _ = resolve_facilities(ev)
            if count is not None:
                credit += _weight(*used)
                status[name] = "derived" + (
                    "" if all(u.validated for u in used) else " (unvalidated)"
                )
                f.evidence_ids += _ids(*used)
                continue
        if e is not None and e.found:
            credit += _weight(e)
            status[name] = "validated" if e.validated else "unvalidated"
            f.evidence_ids += _ids(e)
        else:
            status[name] = e.status if e is not None else "missing"
    f.points = C.MAX_COMPLETENESS * credit / Decimal(len(C.COMPLETENESS_FIELDS))
    f.inputs = {"fields": status}
    return f


def tier_for(score: int) -> str:
    if score >= C.TIER_A_MIN:
        return "A"
    if score >= C.TIER_B_MIN:
        return "B"
    return "C"


# ---------------------------------------------------------------- reason -----------------


def build_reason(
    score: int, ev: EvidenceMap, sector: FactorResult, universe_sector: str | None
) -> str:
    present: list[str] = []
    missing: list[str] = []

    s_ev = _found(ev, "sector")
    label = sector.inputs.get("normalized")
    if s_ev is not None and label:
        present.append(f"{C.SECTOR_DISPLAY.get(label, label)} ({_pages(s_ev)}){_flag(s_ev)}")
    elif universe_sector and label:
        present.append(f"{C.SECTOR_DISPLAY.get(label, label)} (universe list)")
    else:
        missing.append("sector " + _missing_word(ev, "sector"))

    count, used, _how = resolve_facilities(ev)
    if count is not None:
        present.append(f"{int(count)} facilities ({_pages(*used)}){_flag(*used)}")
    else:
        missing.append("facility count " + _missing_word(ev, "facility_count_total"))

    energy = _found(ev, "total_energy_consumption")
    if energy is not None and energy.value_numeric is not None:
        gwh = _fmt_number(gj_to_gwh(energy.value_numeric))
        present.append(f"{gwh} GWh energy ({_pages(energy)}){_flag(energy)}")
    else:
        missing.append("energy consumption " + _missing_word(ev, "total_energy_consumption"))

    iso = ev.get("iso_14001")
    if iso is None or iso.status == "ambiguous":
        missing.append("ISO 14001 status unclear")
    elif iso.status in ("not_found", "not_disclosed"):
        present.append("no ISO 14001 found")
    else:
        certified = parse_bool(iso.value)
        if certified is True:
            present.append(f"ISO 14001 certified ({_pages(iso)}){_flag(iso)}")
        elif certified is False:
            present.append(f"not ISO 14001 certified ({_pages(iso)}){_flag(iso)}")
        else:
            missing.append("ISO 14001 status unclear")

    total, ren = energy, _found(ev, "renewable_energy_consumption")
    share = renewable_share_pct(
        total.value_numeric if total else None, ren.value_numeric if ren else None
    )
    if share is not None and total is not None and ren is not None:
        present.append(f"{_fmt_number(share)}% renewable ({_pages(total, ren)}){_flag(total, ren)}")
    else:
        missing.append("renewable share " + _missing_word(ev, "renewable_energy_consumption"))

    targets = _found(ev, "sustainability_targets")
    if targets is not None:
        kind = (
            "dated targets"
            if (has_dated_target(targets.value) or has_dated_target(targets.quote))
            else "undated targets"
        )
        present.append(f"{kind} ({_pages(targets)}){_flag(targets)}")
    else:
        missing.append("sustainability targets " + _missing_word(ev, "sustainability_targets"))

    head = f"Score {score}: " + (", ".join(present) if present else "no evidence found")
    return head + (f"; {', '.join(missing)}" if missing else "") + "."


# ---------------------------------------------------------------- entry point ------------


def compute_fit(ev: EvidenceMap, *, universe_sector: str | None = None) -> FitResult:
    """Compute the fit score for one filing's evidence. Pure and deterministic."""
    sector = sector_factor(ev, universe_sector)
    facility = facility_factor(ev)
    factors = [
        sector,
        facility,
        energy_factor(ev),
        cert_gap_factor(ev, facility),
        renewable_gap_factor(ev),
        targets_factor(ev),
        geography_factor(ev),
        completeness_factor(ev),
    ]
    total = sum((f.points for f in factors), Decimal(0))
    score = int(total.quantize(Decimal(1), ROUND_HALF_UP))
    score = max(0, min(100, score))
    return FitResult(
        score=score,
        tier=tier_for(score),
        factors=factors,
        reason=build_reason(score, ev, sector, universe_sector),
    )
