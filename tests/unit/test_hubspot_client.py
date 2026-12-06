"""HubSpot client against a mocked session. Never points at a real portal."""

import pytest

from helpers import FakeResponse, FakeSession
from radar.crm.hubspot import (
    RADAR_PROPERTIES,
    TASK_TO_COMPANY_ASSOCIATION,
    HubSpotClient,
    HubSpotError,
    HubSpotQuotaError,
)
from radar.crm.sync import domain_of
from radar.usage import InMemoryUsage


def make(handler, limit: int = 100):
    sleeps: list[float] = []
    usage = InMemoryUsage()
    session = FakeSession(handler)
    c = HubSpotClient(
        "tok-secret",
        usage=usage,
        daily_limit=limit,
        session=session,
        sleep=sleeps.append,
        min_interval=0,
    )  # type: ignore[arg-type]
    return c, session, sleeps, usage


def test_token_only_in_header_and_not_in_repr() -> None:
    c, session, _, _ = make(lambda m, u, k: FakeResponse(payload={"results": []}))
    c.find_company(domain="acme.test", name="Acme")
    _method, url, kw = session.calls[0]
    assert "tok-secret" not in url and kw["headers"]["Authorization"] == "Bearer tok-secret"
    assert "tok-secret" not in repr(c)


def test_find_company_domain_then_name() -> None:
    def handler(m, u, kw):
        flt = kw["json"]["filterGroups"][0]["filters"][0]
        if flt["propertyName"] == "domain":
            return FakeResponse(payload={"results": []})
        return FakeResponse(payload={"results": [{"id": "77"}]})

    c, session, _, _ = make(handler)
    assert c.find_company(domain="acme.test", name="Acme") == "77"
    assert len(session.calls) == 2


def test_missing_properties() -> None:
    c, _, _, _ = make(
        lambda m, u, k: FakeResponse(
            payload={"results": [{"name": "radar_fit_score"}, {"name": "name"}]}
        )
    )
    missing = c.missing_radar_properties()
    assert "radar_fit_score" not in missing and len(missing) == len(RADAR_PROPERTIES) - 1


def test_create_task_associates_company() -> None:
    c, session, _, _ = make(lambda m, u, k: FakeResponse(payload={"id": "9"}))
    assert c.create_task(company_id="77", subject="s", body="b", timestamp_ms=1) == "9"
    body = session.calls[0][2]["json"]
    assert body["associations"][0]["to"]["id"] == "77"
    assert body["associations"][0]["types"][0]["associationTypeId"] == TASK_TO_COMPANY_ASSOCIATION
    assert body["properties"]["hs_task_status"] == "NOT_STARTED"


def test_batch_update_chunks_of_100() -> None:
    c, session, _, _ = make(lambda m, u, k: FakeResponse(payload={}))
    sent = c.batch_update_companies({str(i): {"radar_tier": "A"} for i in range(150)})
    assert sent == 150
    assert [len(call[2]["json"]["inputs"]) for call in session.calls] == [100, 50]


def test_429_retry_after_then_success() -> None:
    responses = [
        FakeResponse(429, headers={"Retry-After": "2"}),
        FakeResponse(503),
        FakeResponse(payload={"id": "1"}),
    ]
    c, _, sleeps, usage = make(lambda m, u, k: responses.pop(0))
    assert c.create_company(name="A", domain=None) == "1"
    assert sleeps == [2.0, 4.0]
    assert [r.status for r in usage.rows] == ["rate_limited", "error", "ok"]


def test_retries_exhausted_and_client_error() -> None:
    c, _, _, _ = make(lambda m, u, k: FakeResponse(503))
    with pytest.raises(HubSpotError):
        c.create_company(name="A", domain=None)
    c2, _, sleeps, _ = make(lambda m, u, k: FakeResponse(400, text_body="bad"))
    with pytest.raises(HubSpotError):
        c2.create_company(name="A", domain=None)
    assert sleeps == []


def test_quota_ceiling() -> None:
    c, _, _, _ = make(lambda m, u, k: FakeResponse(payload={"id": "1"}), limit=1)
    c.create_company(name="A", domain=None)
    with pytest.raises(HubSpotQuotaError):
        c.create_company(name="B", domain=None)
    with pytest.raises(HubSpotQuotaError):
        HubSpotClient("t", usage=InMemoryUsage(), daily_limit=0)
    with pytest.raises(HubSpotError):
        HubSpotClient("", usage=InMemoryUsage(), daily_limit=5)


def test_client_has_no_contact_or_property_creation_methods() -> None:
    names = [n for n in dir(HubSpotClient) if not n.startswith("_")]
    assert not [n for n in names if "contact" in n or "email" in n]
    assert not [n for n in names if n.startswith("create_propert")]


@pytest.mark.parametrize(
    ("website", "domain"),
    [
        ("https://www.Acme.test/about", "acme.test"),
        ("acme.test", "acme.test"),
        (None, None),
        ("", None),
    ],
)
def test_domain_of(website: str | None, domain: str | None) -> None:
    assert domain_of(website) == domain
