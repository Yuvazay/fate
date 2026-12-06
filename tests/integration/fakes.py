"""Scripted LLM answers for the synthetic fixture filing, plus fake HTTP/HubSpot routers.

Every quote below is copied verbatim from tests/fixtures/make_fixture_pdf.py, so validation
passes exactly as it would for a faithful model.
"""

from __future__ import annotations

import json
import re
from typing import Any

from helpers import FakeResponse
from radar.crm.hubspot import RADAR_PROPERTIES


def nf(name: str) -> dict[str, Any]:
    return {"field_name": name, "status": "not_found", "confidence": 0.9}


def found(name: str, value: str, page: int, quote: str, unit: str | None = None) -> dict[str, Any]:
    return {
        "field_name": name,
        "status": "found",
        "value": value,
        "unit": unit,
        "page": page,
        "quote": quote,
        "fiscal_year": "FY 2024-25",
        "confidence": 0.95,
    }


EXTRACTION_ANSWERS: dict[str, dict[str, Any]] = {
    "profile": {
        "items": [
            found(
                "sector",
                "Real estate development and leasing of commercial office parks",
                2,
                "Real estate development and leasing of commercial office parks",
            ),
            found(
                "states_countries_of_operation",
                "6 states in India",
                2,
                "Markets served: 6 states in India",
            ),
        ]
    },
    "facilities": {
        "items": [
            nf("facility_count_total"),
            nf("facility_count_plants"),
            nf("facility_count_offices"),
            found("facility_count_national", "62", 2, "National | 0 | 62 | 62"),
            found("facility_count_international", "Nil", 2, "International | Nil | Nil | Nil"),
        ]
    },
    "energy": {
        "items": [
            found(
                "total_energy_consumption",
                "1,47,600",
                3,
                "Total energy consumption (A+B+C+D+E+F) 1,47,600 GJ",
                "GJ",
            ),
            found(
                "renewable_energy_consumption",
                "14,760",
                3,
                "Total energy consumed from renewable sources 14,760 GJ",
                "GJ",
            ),
            found(
                "energy_intensity",
                "0.021",
                3,
                "Energy intensity per square foot of leased area 0.021 GJ/sq ft",
                "GJ/sq ft",
            ),
            found("scope1_emissions", "2,150", 3, "Total Scope 1 emissions 2,150 tCO2e", "tCO2e"),
            found("scope2_emissions", "29,400", 3, "Total Scope 2 emissions 29,400 tCO2e", "tCO2e"),
        ]
    },
    "environment": {
        "items": [
            found(
                "water_withdrawal",
                "3,85,000",
                3,
                "Total volume of water withdrawal (in kilolitres) 3,85,000 kL",
                "kL",
            ),
            found(
                "waste_generated",
                "1,240",
                3,
                "Total waste generated 1,240 metric tonnes",
                "metric tonnes",
            ),
        ]
    },
    "certifications": {
        "items": [
            nf("iso_14001"),
            nf("iso_45001"),
            nf("iso_50001"),
            found(
                "green_building_certification",
                "IGBC Platinum",
                5,
                "Two office parks hold IGBC Platinum green building certification.",
            ),
        ]
    },
    "targets_assurance": {
        "items": [
            found(
                "sustainability_targets",
                "net zero operational emissions by 2040",
                5,
                "The Company targets net zero operational emissions by 2040.",
            ),
            found(
                "assurance_status",
                "reasonable assurance of BRSR Core by Example Assurance LLP",
                5,
                "reasonable assurance of BRSR Core by Example Assurance LLP",
            ),
            nf("data_collection_notes"),
        ]
    },
}

BRIEF_ANSWER = {
    "opening_line": "Your FY2024-25 BRSR reports 41 GWh of energy use across 62 facilities.",
    "discovery_questions": [
        "How does your team collect energy and maintenance data from each site today?",
        "Who prepares the data that goes to your assurance provider?",
        "Which parts of facility reporting take the most manual effort?",
    ],
}

DRAFT_ANSWER = {
    "subject": "Your 62 facilities and BRSR Core assurance",
    "body": (
        "Hi,\n\nYour FY2024-25 BRSR covers 62 facilities and 41 GWh of energy use, with "
        "reasonable assurance of BRSR Core. Keeping site data consistent enough for an "
        "assurance review is often harder than the reporting itself. Maintenance Suite keeps "
        "maintenance records for every site in one place. Would you be open to a short call "
        "to compare how your team gathers this data today?\n\nBest regards,"
    ),
}


def llm_router(prompt: str) -> Any:
    m = re.search(r"prompt: (extract_(\w+)|brief|draft|classify_signal)", prompt)
    assert m, "unrecognized prompt"
    if m.group(1).startswith("extract_"):
        return EXTRACTION_ANSWERS[m.group(2)]
    if m.group(1) == "brief":
        return BRIEF_ANSWER
    if m.group(1) == "draft":
        return DRAFT_ANSWER
    title = re.search(r"Title: (.*)", prompt)
    t = title.group(1) if title else ""
    if "BRSR" in t or "Change on" in t:
        return {
            "signal_type": "esg_report_released",
            "confidence": 0.9,
            "summary": "The company published its FY2024-25 BRSR.",
        }
    return {"signal_type": "irrelevant", "confidence": 0.8, "summary": "Not about the company."}


class FakeHubSpot:
    """Router for HubSpot API paths; records created companies and tasks."""

    def __init__(self, existing_props: tuple[str, ...] = RADAR_PROPERTIES) -> None:
        self.props = existing_props
        self.companies_created = 0
        self.tasks: dict[str, str] = {}  # subject -> id
        self.batch_updates: list[dict[str, Any]] = []

    def __call__(self, method: str, url: str, kw: dict[str, Any]) -> FakeResponse:
        path = url.replace("https://api.hubapi.com", "")
        body = kw.get("json") or {}
        if path == "/crm/v3/properties/companies":
            return FakeResponse(payload={"results": [{"name": p} for p in self.props]})
        if path == "/crm/v3/objects/companies/search":
            return FakeResponse(payload={"results": []})
        if path == "/crm/v3/objects/companies":
            self.companies_created += 1
            return FakeResponse(payload={"id": f"50{self.companies_created}"})
        if path == "/crm/v3/objects/companies/batch/update":
            self.batch_updates.append(body)
            return FakeResponse(payload={})
        if path == "/crm/v3/objects/tasks/search":
            subject = body["filterGroups"][0]["filters"][0]["value"]
            hit = self.tasks.get(subject)
            return FakeResponse(payload={"results": [{"id": hit}] if hit else []})
        if path == "/crm/v3/objects/tasks":
            tid = f"90{len(self.tasks) + 1}"
            self.tasks[body["properties"]["hs_task_subject"]] = tid
            assert "@" not in json.dumps(body)  # no email addresses written to HubSpot
            return FakeResponse(payload={"id": tid})
        raise AssertionError(f"unexpected HubSpot call {method} {path}")


RSS_TEMPLATE = """<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Fixture Realty releases FY2024-25 BRSR report - Example News</title>
<link>https://news.example/brsr?utm_source=rss</link>
<pubDate>{pub}</pubDate></item>
<item><title>Fixture Realty share price today - Example Markets</title>
<link>https://news.example/stock</link><pubDate>{pub}</pubDate></item>
</channel></rss>"""

ESG_V1 = (
    "<html><body><main><p>Our approach to sustainability across our office parks.</p>"
    "<p>Last updated 1 Jan 2026</p></main></body></html>"
)
ESG_V2 = ESG_V1.replace(
    "</main>",
    "<p>Our Business Responsibility and Sustainability Report for FY 2024-25 is now "
    "available for download.</p></main>",
)
