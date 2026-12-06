"""Registry of extracted fields (CLAUDE.md 7.3; definitions in docs/field_definitions.md).

Each field belongs to exactly one *field group*. One LLM call extracts one group, which keeps
context small. ``renewable_share_pct`` is deliberately NOT here: it is derived in code from two
extracted fields and never asked of the LLM.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FieldKind = Literal["numeric", "integer", "text", "boolean"]
UnitFamily = Literal["energy", "emissions", "water", "waste", "count", "as_disclosed", "none"]


@dataclass(frozen=True)
class FieldSpec:
    name: str
    group: str
    kind: FieldKind
    family: UnitFamily
    description: str


FIELDS: tuple[FieldSpec, ...] = (
    # profile
    FieldSpec(
        "sector",
        "profile",
        "text",
        "none",
        "Industry / business activity as stated in the filing (Section A, activities).",
    ),
    FieldSpec(
        "states_countries_of_operation",
        "profile",
        "text",
        "none",
        "Geographic footprint: number of states/countries or the named locations served.",
    ),
    # facilities
    FieldSpec(
        "facility_count_total",
        "facilities",
        "integer",
        "count",
        "Total number of locations (plants + offices, national + international) from the "
        "BRSR 'Number of locations' table.",
    ),
    FieldSpec(
        "facility_count_plants",
        "facilities",
        "integer",
        "count",
        "Total number of plants (national + international) from the same table.",
    ),
    FieldSpec(
        "facility_count_offices",
        "facilities",
        "integer",
        "count",
        "Total number of offices (national + international) from the same table.",
    ),
    FieldSpec(
        "facility_count_national",
        "facilities",
        "integer",
        "count",
        "The 'Total' cell of the National row of the locations table, as written.",
    ),
    FieldSpec(
        "facility_count_international",
        "facilities",
        "integer",
        "count",
        "The 'Total' cell of the International row of the locations table, as written "
        "('Nil' counts as 0).",
    ),
    # energy and emissions
    FieldSpec(
        "total_energy_consumption",
        "energy",
        "numeric",
        "energy",
        "Total energy consumption for the current FY (BRSR Principle 6, Essential "
        "Indicator 1, the grand total row).",
    ),
    FieldSpec(
        "renewable_energy_consumption",
        "energy",
        "numeric",
        "energy",
        "Total energy consumed from renewable sources for the current FY.",
    ),
    FieldSpec(
        "energy_intensity",
        "energy",
        "numeric",
        "as_disclosed",
        "Energy intensity as disclosed (per rupee of turnover, per unit, per sq ft...).",
    ),
    FieldSpec(
        "scope1_emissions",
        "energy",
        "numeric",
        "emissions",
        "Total Scope 1 GHG emissions for the current FY.",
    ),
    FieldSpec(
        "scope2_emissions",
        "energy",
        "numeric",
        "emissions",
        "Total Scope 2 GHG emissions for the current FY.",
    ),
    # water and waste
    FieldSpec(
        "water_withdrawal",
        "environment",
        "numeric",
        "water",
        "Total volume of water withdrawal for the current FY.",
    ),
    FieldSpec(
        "waste_generated",
        "environment",
        "numeric",
        "waste",
        "Total waste generated for the current FY.",
    ),
    # certifications
    FieldSpec(
        "iso_14001",
        "certifications",
        "boolean",
        "none",
        "Whether the filing states that any facility is certified to ISO 14001.",
    ),
    FieldSpec(
        "iso_45001",
        "certifications",
        "boolean",
        "none",
        "Whether the filing states that any facility is certified to ISO 45001.",
    ),
    FieldSpec(
        "iso_50001",
        "certifications",
        "boolean",
        "none",
        "Whether the filing states that any facility is certified to ISO 50001.",
    ),
    FieldSpec(
        "green_building_certification",
        "certifications",
        "text",
        "none",
        "Green-building certifications mentioned (LEED, IGBC, GRIHA...), as written.",
    ),
    # targets and assurance
    FieldSpec(
        "sustainability_targets",
        "targets_assurance",
        "text",
        "none",
        "Stated net-zero / renewable / water / waste targets, with their target dates.",
    ),
    FieldSpec(
        "assurance_status",
        "targets_assurance",
        "text",
        "none",
        "BRSR Core assurance: provider, type (reasonable/limited) and scope, if stated.",
    ),
    FieldSpec(
        "data_collection_notes",
        "targets_assurance",
        "text",
        "none",
        "Only an explicit statement that data is compiled manually or is incomplete.",
    ),
)

FIELDS_BY_NAME: dict[str, FieldSpec] = {f.name: f for f in FIELDS}
GROUPS: tuple[str, ...] = tuple(dict.fromkeys(f.group for f in FIELDS))


def fields_in_group(group: str) -> list[FieldSpec]:
    """Return the field specs of ``group``; raises KeyError for an unknown group."""
    if group not in GROUPS:
        raise KeyError(f"unknown field group: {group}")
    return [f for f in FIELDS if f.group == group]
