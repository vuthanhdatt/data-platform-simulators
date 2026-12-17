"""Just enough of an advertising-API client for the seeder's one need.

The seeder calls one endpoint, once, for attribution: the campaign ids a paid
signup can be attributed to. It still has to retry, and that is not fussiness.
The API next door injects 429s and 500s on purpose, and
`users.acquisition_campaign_id` is the only column joining the two simulated
source systems -- lose it and `mart_acquisition_retention`, the model the whole
platform exists to produce, comes out empty.

Retries come from urllib3 rather than from a hand-written loop: `Retry` already
honours `Retry-After`, backs off exponentially and caps the total, so there is
nothing here worth writing twice.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

PAGE_SIZE = 250
#: Guards against a server that keeps answering with the same cursor.
MAX_PAGES = 1000


def make_session(total_retries: int = 6) -> requests.Session:
    """A session that retries 429 and 5xx, honouring `Retry-After`."""
    retry = Retry(
        total=total_retries,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        backoff_factor=0.5,
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    session = requests.Session()
    session.mount("http://", HTTPAdapter(max_retries=retry))
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def iter_campaigns(
    base_url: str,
    api_key: str | None = None,
    *,
    session: requests.Session | None = None,
    timeout: float = 30.0,
) -> Iterator[dict[str, Any]]:
    """Yields every campaign, following the API's cursor pagination."""
    http = session or make_session()
    headers = {"Accept": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key

    url = f"{base_url.rstrip('/')}/v1/campaigns"
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        params: dict[str, Any] = {"limit": PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        response = http.get(url, params=params, headers=headers, timeout=timeout)
        response.raise_for_status()
        payload = response.json()

        yield from payload.get("data") or []

        if not payload.get("has_more") or not payload.get("next_cursor"):
            return
        cursor = str(payload["next_cursor"])
    raise RuntimeError(f"Pagination of {url} exceeded {MAX_PAGES} pages.")
