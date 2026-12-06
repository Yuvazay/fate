"""Minimal HubSpot CRM v3 client for the free CRM (service key or private-app token,
both sent as ``Authorization: Bearer``).

Scope of what this client may do (CLAUDE.md 11.4, hubspot-sync skill):
- search / create / update **companies**; read company property definitions;
- search / create **tasks** associated with a company.
It has no method that touches contacts or email addresses, and none that creates properties:
the ``radar_*`` properties are created by hand in HubSpot (docs/hubspot_setup.md).
The token is sent only in the Authorization header and never logged.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import requests

from radar.usage import DailyQuota, UsageTracker

log = logging.getLogger(__name__)

BASE_URL = "https://api.hubapi.com"
TASK_TO_COMPANY_ASSOCIATION = 192  # HUBSPOT_DEFINED task → company
MAX_RETRIES = 4
BATCH_SIZE = 100

RADAR_PROPERTIES: tuple[str, ...] = (
    "radar_fit_score",
    "radar_tier",
    "radar_reason",
    "radar_priority",
    "radar_last_trigger",
    "radar_last_trigger_date",
    "radar_brief_url",
)


class HubSpotError(RuntimeError):
    pass


class HubSpotQuotaError(HubSpotError):
    pass


class HubSpotClient:
    def __init__(
        self,
        token: str,
        *,
        usage: UsageTracker,
        daily_limit: int,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        min_interval: float = 0.15,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not token:
            raise HubSpotError("set HUBSPOT_SERVICE_KEY (or HUBSPOT_PRIVATE_APP_TOKEN) in .env")
        if daily_limit <= 0:
            raise HubSpotQuotaError(
                "HUBSPOT_DAILY_REQUEST_LIMIT not configured; set it from docs/quotas.md"
            )
        self._token = token
        self.usage = usage
        self.quota = DailyQuota("hubspot", daily_limit, usage)
        self.session = session or requests.Session()
        self._sleep = sleep
        self._clock = clock
        self._min_interval = min_interval
        self._last: float | None = None

    def __repr__(self) -> str:  # never expose the token
        return "HubSpotClient(token=***)"

    def _request(
        self, method: str, path: str, json: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES + 1):
            if self.quota.exhausted():
                self.usage.record("hubspot", status="blocked_quota", endpoint=path)
                raise HubSpotQuotaError("daily HubSpot request ceiling reached; stopping")
            if self._last is not None:
                wait = self._min_interval - (self._clock() - self._last)
                if wait > 0:
                    self._sleep(wait)
            self._last = self._clock()
            try:
                resp = self.session.request(
                    method,
                    BASE_URL + path,
                    json=json,
                    headers={
                        "Authorization": f"Bearer {self._token}",
                        "Content-Type": "application/json",
                    },
                    timeout=60,
                )
            except requests.RequestException as exc:
                self.usage.record("hubspot", status="error", endpoint=path)
                if attempt == MAX_RETRIES:
                    raise HubSpotError(f"network error: {type(exc).__name__}") from exc
                self._sleep(min(2.0 * 2**attempt, 60.0))
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                self.usage.record(
                    "hubspot",
                    status="rate_limited" if resp.status_code == 429 else "error",
                    endpoint=path,
                )
                if attempt == MAX_RETRIES:
                    raise HubSpotError(f"HubSpot {resp.status_code} after retries on {path}")
                retry_after = resp.headers.get("Retry-After")
                try:
                    delay = float(retry_after) if retry_after else 2.0 * 2**attempt
                except ValueError:
                    delay = 2.0 * 2**attempt
                self._sleep(min(delay, 60.0))
                continue
            self.usage.record("hubspot", status="ok" if resp.ok else "error", endpoint=path)
            if not resp.ok:
                raise HubSpotError(f"HubSpot {resp.status_code} on {path}: {resp.text[:200]}")
            if not resp.content:
                return {}
            data: dict[str, Any] = resp.json()
            return data
        raise HubSpotError("unreachable")  # pragma: no cover

    # ------------------------------------------------------------------ properties ------
    def company_property_names(self) -> set[str]:
        data = self._request("GET", "/crm/v3/properties/companies")
        return {p["name"] for p in data.get("results", [])}

    def missing_radar_properties(self) -> list[str]:
        existing = self.company_property_names()
        return [p for p in RADAR_PROPERTIES if p not in existing]

    # ------------------------------------------------------------------ companies -------
    def _search_one(
        self, obj: str, prop: str, value: str, props: list[str]
    ) -> dict[str, Any] | None:
        data = self._request(
            "POST",
            f"/crm/v3/objects/{obj}/search",
            {
                "filterGroups": [
                    {"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}
                ],
                "properties": props,
                "limit": 2,
            },
        )
        results = data.get("results", [])
        if len(results) > 1:
            log.warning(
                "%d HubSpot %s match %s=%r; using the first", len(results), obj, prop, value
            )
        return results[0] if results else None

    def find_company(self, *, domain: str | None, name: str) -> str | None:
        if domain:
            hit = self._search_one("companies", "domain", domain, ["name", "domain"])
            if hit:
                return str(hit["id"])
        hit = self._search_one("companies", "name", name, ["name", "domain"])
        return str(hit["id"]) if hit else None

    def create_company(self, *, name: str, domain: str | None) -> str:
        props = {"name": name}
        if domain:
            props["domain"] = domain
        data = self._request("POST", "/crm/v3/objects/companies", {"properties": props})
        return str(data["id"])

    def batch_update_companies(self, updates: dict[str, dict[str, str]]) -> int:
        """Update properties for many companies, in batches of 100. Returns rows sent."""
        items = [{"id": cid, "properties": props} for cid, props in updates.items()]
        for i in range(0, len(items), BATCH_SIZE):
            self._request(
                "POST",
                "/crm/v3/objects/companies/batch/update",
                {"inputs": items[i : i + BATCH_SIZE]},
            )
        return len(items)

    # ------------------------------------------------------------------ tasks -----------
    def find_task_by_subject(self, subject: str) -> str | None:
        hit = self._search_one("tasks", "hs_task_subject", subject, ["hs_task_subject"])
        return str(hit["id"]) if hit else None

    def create_task(self, *, company_id: str, subject: str, body: str, timestamp_ms: int) -> str:
        data = self._request(
            "POST",
            "/crm/v3/objects/tasks",
            {
                "properties": {
                    "hs_task_subject": subject,
                    "hs_task_body": body,
                    "hs_timestamp": str(timestamp_ms),
                    "hs_task_status": "NOT_STARTED",
                    "hs_task_priority": "HIGH",
                    "hs_task_type": "TODO",
                },
                "associations": [
                    {
                        "to": {"id": company_id},
                        "types": [
                            {
                                "associationCategory": "HUBSPOT_DEFINED",
                                "associationTypeId": TASK_TO_COMPANY_ASSOCIATION,
                            }
                        ],
                    }
                ],
            },
        )
        return str(data["id"])
