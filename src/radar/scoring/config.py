"""Scoring constants (CLAUDE.md 9). Documented with rationale in docs/scoring.md.

Any change here to weights, bands, thresholds, inputs or formula requires bumping
``SCORING_VERSION`` (fit) or ``TIMING_VERSION`` (timing/priority), updating docs/scoring.md and
re-running the scoring tests. Old scores are never rewritten; accounts are re-scored.
"""

from __future__ import annotations

from decimal import Decimal

SCORING_VERSION = "fit-v1"
TIMING_VERSION = "timing-v1"

# --- Fit factor maxima (sum = 100) -------------------------------------------------------
MAX_SECTOR = Decimal(15)
MAX_FACILITY = Decimal(20)
MAX_ENERGY = Decimal(20)
MAX_CERT_GAP = Decimal(15)
MAX_RENEWABLE_GAP = Decimal(5)
MAX_TARGETS = Decimal(5)
MAX_GEOGRAPHY = Decimal(5)
MAX_COMPLETENESS = Decimal(15)

# Fields found but not validated count at this fraction of their points (CLAUDE.md 9.1).
UNVALIDATED_WEIGHT = Decimal("0.5")

# Target sectors (normalized labels). Owner to confirm (CLAUDE.md 18).
TARGET_SECTORS: frozenset[str] = frozenset(
    {"real_estate", "it_ites", "manufacturing", "healthcare", "retail", "hospitality", "bfsi"}
)

# Ordered: first match wins (e.g. "hospital" before "pharmaceutical manufacturing").
SECTOR_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "real_estate",
        (
            "real estate investment trust",
            "reit",
            "real estate",
            "realty",
            "commercial office",
            "property development",
            "leasing of commercial",
        ),
    ),
    ("hospitality", ("hotel", "hospitality", "resort")),
    ("healthcare", ("hospital", "healthcare", "health care", "diagnostic")),
    ("retail", ("retail", "supermarket", "hypermarket", "department store")),
    ("bfsi", ("bank", "banking", "insurance", "financial services", "nbfc", "lending")),
    (
        "it_ites",
        (
            "information technology",
            "software",
            "it services",
            "it-enabled",
            "ites",
            "business process",
            "technology services",
            "consulting",
        ),
    ),
    (
        "manufacturing",
        (
            "manufactur",
            "cement",
            "steel",
            "automobile",
            "auto component",
            "chemical",
            "pharmaceutical",
            "fmcg",
            "textile",
            "engineering",
            "paints",
            "consumer goods",
            "metals",
            "fertili",
            "refin",
        ),
    ),
)

SECTOR_DISPLAY: dict[str, str] = {
    "real_estate": "Real estate",
    "it_ites": "IT/ITES",
    "manufacturing": "Manufacturing",
    "healthcare": "Healthcare",
    "retail": "Retail",
    "hospitality": "Hospitality",
    "bfsi": "BFSI",
    "other": "Other sector",
}

# (minimum count, points): first threshold met wins. 0 facilities → 0 points.
FACILITY_BANDS: tuple[tuple[int, Decimal], ...] = (
    (51, Decimal(20)),
    (21, Decimal(15)),
    (6, Decimal(10)),
    (1, Decimal(5)),
)

# (minimum GJ, points). 3,600 GJ = 1 GWh. Any positive energy earns the lowest band.
ENERGY_BANDS_GJ: tuple[tuple[Decimal, Decimal], ...] = (
    (Decimal(720_000), Decimal(20)),  # >= 200 GWh
    (Decimal(180_000), Decimal(15)),  # >= 50 GWh
    (Decimal(36_000), Decimal(10)),  # >= 10 GWh
    (Decimal("0.000001"), Decimal(5)),
)

# (renewable share strictly below %, points). Low renewable share = bigger gap = more points.
RENEWABLE_GAP_BANDS: tuple[tuple[Decimal, Decimal], ...] = (
    (Decimal(10), Decimal(5)),
    (Decimal(30), Decimal(3)),
    (Decimal(60), Decimal(1)),
)

TARGETS_DATED_POINTS = Decimal(5)
TARGETS_UNDATED_POINTS = Decimal(2)

# Facilio's served regions (owner to confirm). India plus states/UTs as written in filings.
SERVED_REGION_TERMS: tuple[str, ...] = (
    "india",
    "pan-india",
    "pan india",
    "andhra pradesh",
    "arunachal pradesh",
    "assam",
    "bihar",
    "chhattisgarh",
    "goa",
    "gujarat",
    "haryana",
    "himachal pradesh",
    "jharkhand",
    "karnataka",
    "kerala",
    "madhya pradesh",
    "maharashtra",
    "manipur",
    "meghalaya",
    "mizoram",
    "nagaland",
    "odisha",
    "punjab",
    "rajasthan",
    "sikkim",
    "tamil nadu",
    "telangana",
    "tripura",
    "uttar pradesh",
    "uttarakhand",
    "west bengal",
    "delhi",
    "jammu",
    "ladakh",
    "puducherry",
    "chandigarh",
    "national",
)

# Fields counted by the data-completeness factor.
COMPLETENESS_FIELDS: tuple[str, ...] = (
    "sector",
    "facility_count_total",
    "total_energy_consumption",
    "renewable_energy_consumption",
    "scope1_emissions",
    "scope2_emissions",
    "water_withdrawal",
    "waste_generated",
    "iso_14001",
    "sustainability_targets",
)

CERT_FIELDS: tuple[str, ...] = ("iso_14001", "iso_50001", "green_building_certification")

# --- Tiers -------------------------------------------------------------------------------
TIER_A_MIN = 75
TIER_B_MIN = 50

# --- Timing (CLAUDE.md 9.3; taxonomy in docs/signal_taxonomy.md) ---------------------------
SIGNAL_BASE_SCORES: dict[str, int] = {
    "facility_expansion": 90,
    "esg_report_released": 80,
    "hiring_cluster": 70,
    "certification_news": 60,
    "sustainability_target": 60,
    "hiring_single": 45,
    "generic_mention": 20,
    "irrelevant": 0,
}
DEFAULT_HALF_LIFE_DAYS = 21.0
HALF_LIFE_DAYS: dict[str, float] = {}  # per-type overrides; empty = default for all
MAX_SIGNAL_AGE_DAYS = 90.0  # older than this → 0
CORROBORATION_BONUS_PER_TYPE = 5
CORROBORATION_BONUS_CAP = 10

# --- Priority (CLAUDE.md 9.4) --------------------------------------------------------------
HIGH_FIT_TIER_B_MIN_SCORE = 65  # tier B counts as high fit at or above this score
LIVE_SIGNAL_MIN_TIMING = 50
