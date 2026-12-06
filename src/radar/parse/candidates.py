"""Candidate page selection (CLAUDE.md 7.2 step 4): the main token-saving measure.

Pages are scored per field group by weighted keyword hits; only the top pages (plus one page
of context either side) are sent to the LLM. Pure functions.

Bump ``PAGE_SELECTION_VERSION`` whenever keywords, weights or ``top_k`` change, and run the
eval harness: page selection changes alter extraction accuracy.
"""

from __future__ import annotations

import re

PAGE_SELECTION_VERSION = "ps-v2"
DEFAULT_TOP_K = 3
DEFAULT_CONTEXT = 1

GROUP_KEYWORDS: dict[str, dict[str, int]] = {
    "profile": {
        "details of business activities": 5,
        "description of main activity": 5,
        "description of business activity": 5,
        "products/services sold": 3,
        "nic code": 3,
        "markets served": 4,
        "number of locations": 2,
        "states": 1,
        "countries": 1,
    },
    "facilities": {
        "number of locations": 6,
        "number of plants": 5,
        "plants": 2,
        "offices": 2,
        "national": 1,
        "international": 1,
    },
    "energy": {
        "total energy consumption": 6,
        "energy consumption": 3,
        "renewable sources": 3,
        "non-renewable": 3,
        "energy intensity": 3,
        "gigajoule": 2,
        "gj": 1,
        "scope 1": 3,
        "scope 2": 3,
        "tco2": 2,
        "tco2e": 2,
        "co2 equivalent": 2,
    },
    "environment": {
        "water withdrawal": 6,
        "total volume of water": 4,
        "kilolitres": 2,
        "waste generated": 6,
        "total waste": 4,
        "hazardous waste": 2,
        "metric tonnes": 1,
    },
    "certifications": {
        "iso 14001": 6,
        "iso 45001": 5,
        "iso 50001": 6,
        "leed": 4,
        "igbc": 4,
        "griha": 4,
        "green building": 4,
        "certified": 1,
        "certification": 1,
    },
    "targets_assurance": {
        "net zero": 5,
        "net-zero": 5,
        "carbon neutral": 4,
        "target": 1,
        "reasonable assurance": 6,
        "limited assurance": 5,
        "assurance provider": 5,
        "brsr core": 5,
        "independent assessment": 3,
        "manually": 2,
        "data collection": 2,
        # ps-v2: pages that only say data is estimated / compiled, or that the BRSR was not
        # assessed, were never sent (eval 2026-12-07, Lotuscare data note).
        "estimated": 2,
        "compiled": 2,
        "independently assessed": 3,
        "not been independently": 3,
    },
}


def score_page(text: str, keywords: dict[str, int]) -> int:
    """Sum of weight × occurrences of each keyword (case-insensitive, word-bounded)."""
    lowered = text.lower()
    total = 0
    for keyword, weight in keywords.items():
        pattern = r"(?<![a-z0-9])" + re.escape(keyword) + r"(?![a-z0-9])"
        total += weight * len(re.findall(pattern, lowered))
    return total


def select_candidate_pages(
    pages: dict[int, str],
    group: str,
    *,
    top_k: int = DEFAULT_TOP_K,
    context: int = DEFAULT_CONTEXT,
) -> list[int]:
    """Return sorted page numbers to send to the LLM for ``group``.

    Takes the ``top_k`` highest-scoring pages (ties broken by lower page number) that score
    above zero, and adds ``context`` neighbouring pages on each side that exist in ``pages``.
    Returns [] when no page matches: the caller records every field as ``not_found`` without
    spending an LLM call.
    """
    keywords = GROUP_KEYWORDS[group]
    scored = [(score_page(text, keywords), n) for n, text in pages.items()]
    best = sorted((s for s in scored if s[0] > 0), key=lambda s: (-s[0], s[1]))[:top_k]
    chosen: set[int] = set()
    for _, n in best:
        for m in range(n - context, n + context + 1):
            if m in pages:
                chosen.add(m)
    return sorted(chosen)
