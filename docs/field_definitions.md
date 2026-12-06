# Field definitions

Registry: `src/radar/extract/fields.py`. Each field belongs to one field group; one LLM call
extracts one group from that group's candidate pages (`src/radar/parse/candidates.py`).
Prompts: `prompts/extract_<group>_<version>.md`.

Statuses: `found` (value + page + verbatim quote), `not_disclosed` (the document says not
applicable / not disclosed), `not_found` (searched candidate pages, nothing), `ambiguous`
(conflicting values, or the model read a different fiscal year than the filing's).

| Field | Group | Kind | Normalized unit | BRSR source / notes |
|---|---|---|---|---|
| `sector` | profile | text | — | Section A, details of business activities. As stated; normalized to a sector label in code. |
| `states_countries_of_operation` | profile | text | — | Section A, markets served. |
| `facility_count_total` | facilities | integer | count | Locations table overall total, **only if written**. |
| `facility_count_plants` | facilities | integer | count | Single written total for plants. |
| `facility_count_offices` | facilities | integer | count | Single written total for offices. |
| `facility_count_national` | facilities | integer | count | "Total" cell of the National row. |
| `facility_count_international` | facilities | integer | count | "Total" cell of the International row ("Nil" = 0; "-"/blank = not found). |
| `total_energy_consumption` | energy | numeric | GJ | Principle 6 EI 1, grand total row, current FY. |
| `renewable_energy_consumption` | energy | numeric | GJ | Total energy from renewable sources. |
| `energy_intensity` | energy | numeric | as disclosed | Value and denominator kept as written. |
| `scope1_emissions` | energy | numeric | tCO2e | Principle 6 EI 7. |
| `scope2_emissions` | energy | numeric | tCO2e | Principle 6 EI 7. |
| `water_withdrawal` | environment | numeric | kL | Principle 6 EI 3, total withdrawal. |
| `waste_generated` | environment | numeric | t (metric tonnes) | Principle 6 EI 9, total. |
| `iso_14001` | certifications | boolean | — | "Yes" only if stated certified; "No" only if stated not certified. |
| `iso_45001` | certifications | boolean | — | As above. |
| `iso_50001` | certifications | boolean | — | As above. |
| `green_building_certification` | certifications | text | — | LEED / IGBC / GRIHA with level, as written. |
| `sustainability_targets` | targets_assurance | text | — | Dated targets, quoted. |
| `assurance_status` | targets_assurance | text | — | BRSR Core assurance provider and type. |
| `data_collection_notes` | targets_assurance | text | — | Only an explicit statement of manual / incomplete data. |

**Derived in code, never asked of the LLM:** `renewable_share_pct` (renewable ÷ total × 100),
the facility total from National + International or plants + offices, and GWh for display.

## Unit normalization (`src/radar/extract/units.py`)
- Energy → GJ: kWh × 0.0036, MWh × 3.6, GWh × 3,600, TJ × 1,000, MJ × 0.001, PJ × 10⁶.
- Emissions → tCO2e: kt × 1,000, kg × 0.001. `MT`/`MTCO2e` = **metric** tonnes (BRSR usage).
- Water → kL: m³ = kL, litres × 0.001, `ML`/megalitres/million litres × 1,000.
- Waste → t: kg × 0.001, kt × 1,000, `MT` = metric tonnes.
- Indian formats: `1,23,456` grouping; lakh = 10⁵, crore = 10⁷ (in the value or before the unit).
- "Nil"/"Zero" = 0; "-", "NA", "Not applicable" = no number.
- Missing or unrecognized unit → normalized value null, note `unit_unclear` (never guessed).

## Validation (`src/radar/extract/validation.py`, CLAUDE.md 7.5)
- Quote must appear on the stated page's cached text (page text + pdfplumber table text),
  after NFKC (ligatures), quote/dash unification, lowercasing and whitespace collapsing.
- The first number of a numeric value must appear in the quote; quotes ≤ 300 characters.
- Ranges: non-negative; counts are integers ≤ 1,000,000; unit recognized.
- Cross-field: renewable ≤ total energy; plants + offices = total and national +
  international = total when all are present (the total fails).
