"""The fixed signal taxonomy (docs/signal_taxonomy.md). Change it only together with the
classifier prompt, ``scoring.config.SIGNAL_BASE_SCORES`` and the tests."""

from __future__ import annotations

from typing import Literal

from radar.scoring.config import SIGNAL_BASE_SCORES

# Types the LLM may assign to a news item or an ESG page change.
LlmSignalType = Literal[
    "facility_expansion",
    "esg_report_released",
    "certification_news",
    "sustainability_target",
    "generic_mention",
    "irrelevant",
]
LLM_SIGNAL_TYPES: tuple[str, ...] = (
    "facility_expansion",
    "esg_report_released",
    "certification_news",
    "sustainability_target",
    "generic_mention",
    "irrelevant",
)
# Types assigned by deterministic rules (job postings), never by the LLM.
RULE_SIGNAL_TYPES: tuple[str, ...] = ("hiring_cluster", "hiring_single")
ALL_SIGNAL_TYPES: tuple[str, ...] = LLM_SIGNAL_TYPES + RULE_SIGNAL_TYPES

assert set(ALL_SIGNAL_TYPES) == set(SIGNAL_BASE_SCORES), "taxonomy and base scores diverged"
