---
name: brsr-extraction
description: Use when writing, editing or tuning LLM prompts that extract fields from BRSR (Business Responsibility and Sustainability Report) filings, or when changing extraction field definitions, unit handling or page selection.
---

# BRSR extraction

## Hard rules
1. **Never guess a value.** If the field is not stated on the supplied pages, return `null` with a `reason` (e.g. `not_disclosed`, `not_on_pages`, `ambiguous`). A null is always better than a plausible number.
2. **The quote must be on the page.** Every non-null value carries a `source_quote` and `page` number. The quote must appear verbatim in that page's cached text; validation rejects any value whose quote cannot be found.
3. **Correct reporting year.** BRSR tables show the current and previous financial year side by side. Extract the current FY unless the field says otherwise, and record `fiscal_year`.
4. **Structured JSON only.** Output must validate against the Pydantic schema for the field set. No prose, no markdown fences.

## Unit normalization
Store the raw value and unit as given, plus a normalized value:
- Energy → **GJ** (1 kWh = 0.0036 GJ; 1 MWh = 3.6 GJ; 1 TJ = 1000 GJ)
- Emissions → **tCO2e** (1 ktCO2e = 1000 tCO2e)
- Water → **kL** (1 m³ = 1 kL; 1 ML = 1000 kL)
- Handle Indian number formats (lakh = 1e5, crore = 1e7) and comma grouping like `1,23,456`.
- If the unit is missing or unclear, set the normalized value to null and the reason to `unit_unclear`.

## Prompt versioning
- Prompts live as files with a version in the name or header (e.g. `prompts/extract_energy_v3.txt`). Never edit a released version in place; copy it to the next version.
- Every extraction row records `prompt_version` and `model`.
- After any prompt, model or page-selection change, run the **eval-harness** skill before merging.

## Field definitions
Full table: `docs/field_definitions.md`; registry: `src/radar/extract/fields.py`; prompts:
`prompts/extract_<group>_<version>.md`. Groups and fields:
- profile: `sector`, `states_countries_of_operation`
- facilities: `facility_count_total`, `_plants`, `_offices`, `_national`, `_international`
  (counts as written; totals are summed in code, never by the LLM)
- energy: `total_energy_consumption` (GJ), `renewable_energy_consumption` (GJ),
  `energy_intensity` (as disclosed), `scope1_emissions`, `scope2_emissions` (tCO2e)
- environment: `water_withdrawal` (kL), `waste_generated` (t)
- certifications: `iso_14001`, `iso_45001`, `iso_50001` (Yes/No), `green_building_certification`
- targets_assurance: `sustainability_targets`, `assurance_status`, `data_collection_notes`

Statuses follow CLAUDE.md 7.3 (`found` / `not_disclosed` / `not_found` / `ambiguous`) with an
optional `reason`; a model-reported fiscal year that differs from the filing's makes the item
`ambiguous` with note `wrong_year`. Page selection version: `PAGE_SELECTION_VERSION` in
`src/radar/parse/candidates.py`.
