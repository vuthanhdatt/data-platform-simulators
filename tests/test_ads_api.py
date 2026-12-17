"""The mock API must behave like the real thing: auth, pagination, restatement."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from simulators.ads_api import app as api_module
from simulators.ads_api.models import AdsSimulation

API_KEY = "local-dev-key"
AUTH = {"X-API-Key": API_KEY}


@pytest.fixture
def client() -> Iterator[TestClient]:
    """A client over a freshly seeded simulation with chaos switched off."""
    api_module.config.api_key = API_KEY
    api_module.config.rate_limit_rate = 0.0
    api_module.config.failure_rate = 0.0
    api_module.config.tick_seconds = 0
    api_module.simulation = AdsSimulation(seed=1, campaign_count=7, history_days=40)
    with TestClient(api_module.app) as test_client:
        yield test_client


def test_healthz_needs_no_auth(client: TestClient) -> None:
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["campaigns"] == 7


def test_campaigns_require_the_api_key(client: TestClient) -> None:
    response = client.get("/v1/campaigns")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == 401


def test_wrong_api_key_is_rejected(client: TestClient) -> None:
    assert client.get("/v1/campaigns", headers={"X-API-Key": "nope"}).status_code == 401


def test_campaigns_paginate_through_every_row(client: TestClient) -> None:
    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        response = client.get("/v1/campaigns", params={"limit": 3, "cursor": cursor}, headers=AUTH)
        assert response.status_code == 200
        body = response.json()
        seen.extend(row["campaign_id"] for row in body["data"])
        pages += 1
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]
    assert pages == 3
    assert len(seen) == 7
    assert len(set(seen)) == 7


def test_page_size_cap_is_enforced(client: TestClient) -> None:
    assert client.get("/v1/campaigns", params={"limit": 10_000}, headers=AUTH).status_code == 422


def test_malformed_cursor_is_rejected(client: TestClient) -> None:
    response = client.get("/v1/campaigns", params={"cursor": "not-base64!"}, headers=AUTH)
    assert response.status_code == 400


def test_updated_since_filters_campaigns(client: TestClient) -> None:
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    body = client.get("/v1/campaigns", params={"updated_since": future}, headers=AUTH).json()
    assert body["data"] == []
    assert body["total"] == 0


def test_updated_since_must_be_iso8601(client: TestClient) -> None:
    response = client.get("/v1/campaigns", params={"updated_since": "yesterday"}, headers=AUTH)
    assert response.status_code == 400


def test_tick_bumps_updated_at_so_incremental_reads_see_it(client: TestClient) -> None:
    before = datetime.now(UTC).isoformat()
    changed = client.post("/v1/_admin/tick", params={"campaign_changes": 2}).json()
    assert changed["campaigns_changed"] == 2
    body = client.get("/v1/campaigns", params={"updated_since": before}, headers=AUTH).json()
    assert body["total"] >= 2


def test_tick_restates_recent_days_with_a_new_revision(client: TestClient) -> None:
    today = datetime.now(UTC).date().isoformat()
    first = client.get(
        "/v1/insights",
        params={"start_date": today, "end_date": today, "limit": 250},
        headers=AUTH,
    ).json()["data"]
    assert first, "the simulation should have stats for today"
    assert {row["revision"] for row in first} == {1}

    client.post("/v1/_admin/tick")
    second = client.get(
        "/v1/insights",
        params={"start_date": today, "end_date": today, "limit": 250},
        headers=AUTH,
    ).json()["data"]
    restated = [row for row in second if row["revision"] > 1]
    assert restated, "a tick must restate at least one of today's rows"


def test_insights_reject_an_inverted_date_range(client: TestClient) -> None:
    response = client.get(
        "/v1/insights",
        params={"start_date": "2025-02-01", "end_date": "2025-01-01"},
        headers=AUTH,
    )
    assert response.status_code == 400


def test_insights_reject_a_malformed_date(client: TestClient) -> None:
    response = client.get("/v1/insights", params={"start_date": "01-01-2025"}, headers=AUTH)
    assert response.status_code == 400


def test_unknown_campaign_is_404(client: TestClient) -> None:
    assert client.get("/v1/campaigns/cmp_missing", headers=AUTH).status_code == 404


def test_rate_limiting_sets_retry_after(client: TestClient) -> None:
    api_module.config.rate_limit_rate = 1.0
    try:
        response = client.get("/v1/campaigns", headers=AUTH)
        assert response.status_code == 429
        assert response.headers["Retry-After"] == "1"
    finally:
        api_module.config.rate_limit_rate = 0.0


def test_failure_rate_produces_500s(client: TestClient) -> None:
    api_module.config.failure_rate = 1.0
    try:
        assert client.get("/v1/campaigns", headers=AUTH).status_code == 500
    finally:
        api_module.config.failure_rate = 0.0


def test_simulation_is_deterministic_for_a_seed() -> None:
    first = AdsSimulation(seed=99, campaign_count=5, history_days=20)
    second = AdsSimulation(seed=99, campaign_count=5, history_days=20)
    assert list(first.campaigns) == list(second.campaigns)
    assert [c.name for c in first.campaigns.values()] == [c.name for c in second.campaigns.values()]
