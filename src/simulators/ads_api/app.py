"""FastAPI application serving the mock advertising API.

Deliberately awkward in the ways real ad platforms are awkward:

* API-key auth on every endpoint (`X-API-Key`)
* opaque cursor pagination with a server-chosen page size cap
* rate limiting that answers 429 with `Retry-After`
* a configurable share of 500s
* recent days are restated, so the same day is returned more than once over
  time with an increasing `revision`

That is the point: the dlt source has to handle all of it, and the tests can
prove it does.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import os
import random
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse

from simulators.ads_api.models import AdsSimulation

MAX_PAGE_SIZE = 250
DEFAULT_PAGE_SIZE = 100


class ApiConfig:
    """Behaviour knobs, all from the environment."""

    def __init__(self) -> None:
        self.api_key = os.environ.get("ADS_API_KEY", "local-dev-key")
        self.seed = int(os.environ.get("ADS_API_SEED", "42"))
        self.campaign_count = int(os.environ.get("ADS_API_CAMPAIGNS", "24"))
        self.history_days = int(os.environ.get("ADS_API_HISTORY_DAYS", "120"))
        # 0.0 in tests, non-zero in compose so retry behaviour is exercised.
        self.rate_limit_rate = float(os.environ.get("ADS_API_RATE_LIMIT_RATE", "0.0"))
        self.failure_rate = float(os.environ.get("ADS_API_FAILURE_RATE", "0.0"))
        self.tick_seconds = int(os.environ.get("ADS_API_TICK_SECONDS", "0"))


config = ApiConfig()
simulation = AdsSimulation(
    seed=config.seed,
    campaign_count=config.campaign_count,
    history_days=config.history_days,
)
_chaos_random = random.Random(config.seed + 1)


async def _tick_forever() -> None:
    while True:
        await asyncio.sleep(config.tick_seconds)
        simulation.tick()


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Starts the simulation clock, when one is configured."""
    task: asyncio.Task[None] | None = None
    if config.tick_seconds > 0:
        task = asyncio.create_task(_tick_forever())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    title="Mock Advertising API",
    version="1.0.0",
    description="Stand-in for a Meta/Google-Ads-style campaign reporting API.",
    lifespan=lifespan,
)


def require_api_key(x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None) -> None:
    """Rejects a request without the configured API key."""
    if x_api_key != config.api_key:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header.")


def inject_chaos() -> None:
    """Fails a configurable share of requests, the way a real API does."""
    roll = _chaos_random.random()
    if roll < config.rate_limit_rate:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded.",
            headers={"Retry-After": "1"},
        )
    if roll < config.rate_limit_rate + config.failure_rate:
        raise HTTPException(status_code=500, detail="Upstream reporting service unavailable.")


Guards = [Depends(require_api_key), Depends(inject_chaos)]


def _encode_cursor(offset: int) -> str:
    return base64.urlsafe_b64encode(f"offset:{offset}".encode()).decode()


def _decode_cursor(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        prefix, value = raw.split(":", 1)
        if prefix != "offset":
            raise ValueError(prefix)
        return max(int(value), 0)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Malformed cursor.") from exc


def _page(rows: list[dict[str, Any]], offset: int, limit: int) -> dict[str, Any]:
    window = rows[offset : offset + limit]
    next_offset = offset + len(window)
    has_more = next_offset < len(rows)
    return {
        "data": window,
        "next_cursor": _encode_cursor(next_offset) if has_more else None,
        "has_more": has_more,
        "total": len(rows),
    }


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, Any]:
    """Liveness probe; no auth and no chaos, so the load balancer stays happy."""
    return {
        "status": "ok",
        "campaigns": len(simulation.campaigns),
        "stat_rows": len(simulation.stats),
        "ticks": simulation.ticks,
    }


@app.get("/v1/campaigns", dependencies=Guards)
def list_campaigns(
    updated_since: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """Campaign metadata, oldest change first, filtered by `updated_since`."""
    since: datetime | None = None
    if updated_since:
        try:
            since = datetime.fromisoformat(updated_since)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="updated_since must be ISO-8601.") from exc
        if since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
    rows = [campaign.to_api() for campaign in simulation.list_campaigns(since)]
    return _page(rows, _decode_cursor(cursor), limit)


@app.get("/v1/campaigns/{campaign_id}", dependencies=Guards)
def get_campaign(campaign_id: str) -> dict[str, Any]:
    """A single campaign."""
    campaign = simulation.campaigns.get(campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="No such campaign.")
    return campaign.to_api()


@app.get("/v1/insights", dependencies=Guards)
def list_insights(
    start_date: Annotated[str | None, Query()] = None,
    end_date: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
) -> dict[str, Any]:
    """Daily performance per campaign, between `start_date` and `end_date`."""
    today = datetime.now(UTC).date()
    start = _parse_date(start_date, today - timedelta(days=30))
    end = _parse_date(end_date, today)
    if start > end:
        raise HTTPException(status_code=400, detail="start_date must not be after end_date.")
    rows = [stat.to_api() for stat in simulation.list_stats(start, end)]
    return _page(rows, _decode_cursor(cursor), limit)


@app.post("/v1/_admin/tick", include_in_schema=False)
def admin_tick(campaign_changes: Annotated[int, Query(ge=0, le=100)] = 3) -> dict[str, int]:
    """Advances the simulation one step. Not part of the public API surface."""
    return simulation.tick(campaign_changes=campaign_changes)


@app.exception_handler(HTTPException)
def http_exception_handler(_: Any, exc: HTTPException) -> Response:
    """Shapes errors the way the real API does, keeping `Retry-After` intact."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.status_code, "message": exc.detail}},
        headers=exc.headers,
    )


def _parse_date(value: str | None, default: date) -> date:
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{value!r} is not an ISO-8601 date.") from exc
