"""The seeder's client: pagination, and the retry that attribution depends on.

Every test here drives a real `requests.Session` over a real socket, against a
tiny stand-in server. A FastAPI `TestClient` would be the obvious shortcut, but
it is an httpx client wearing a `.get()` -- it raises httpx's exceptions, ignores
the `timeout` argument, and never touches the urllib3 adapter where all the
retry behaviour actually lives. Half of what this module does would go untested.
The mock API's own behaviour is covered in `test_ads_api.py`, where a
`TestClient` is the right tool.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from simulators.appdb.ads_client import iter_campaigns, make_session

API_KEY = "local-dev-key"


@dataclass
class Behaviour:
    """What the stand-in server should do, and what it saw."""

    #: Campaign ids to serve, one page each.
    pages: list[list[str]] = field(default_factory=list)
    #: Number of leading requests to answer with 429 before serving anything.
    rate_limit_first: int = 0
    #: Serve a 401 to every request, as the real API does without a key.
    require_key: bool = True

    rate_limited: int = 0
    requests_seen: list[dict[str, list[str]]] = field(default_factory=list)


class _Handler(BaseHTTPRequestHandler):
    behaviour: Behaviour

    def do_GET(self) -> None:  # BaseHTTPRequestHandler's spelling, not ours
        behaviour = type(self).behaviour
        query = parse_qs(urlparse(self.path).query)
        behaviour.requests_seen.append(query)

        if behaviour.require_key and self.headers.get("X-API-Key") != API_KEY:
            self._send(401, {"error": {"code": 401, "message": "Invalid X-API-Key."}})
            return

        if behaviour.rate_limited < behaviour.rate_limit_first:
            behaviour.rate_limited += 1
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.end_headers()
            return

        index = int(query.get("cursor", ["0"])[0])
        page = behaviour.pages[index] if index < len(behaviour.pages) else []
        has_more = index + 1 < len(behaviour.pages)
        self._send(
            200,
            {
                "data": [{"campaign_id": cid} for cid in page],
                "next_cursor": str(index + 1) if has_more else None,
                "has_more": has_more,
            },
        )

    def _send(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        """Keeps the test output readable."""


@pytest.fixture
def serve() -> Iterator[object]:
    """Starts a stand-in ads API and returns its base URL."""
    servers: list[HTTPServer] = []
    threads: list[threading.Thread] = []

    def start(behaviour: Behaviour) -> str:
        _Handler.behaviour = behaviour
        server = HTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append(server)
        threads.append(thread)
        return f"http://127.0.0.1:{server.server_port}"

    try:
        yield start
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
        for thread in threads:
            thread.join(timeout=5)


def test_every_page_is_followed_to_the_end(serve: object) -> None:
    behaviour = Behaviour(pages=[["a", "b"], ["c"], ["d", "e"]])
    url = serve(behaviour)  # type: ignore[operator]

    campaigns = list(iter_campaigns(url, API_KEY, session=make_session()))

    assert [c["campaign_id"] for c in campaigns] == ["a", "b", "c", "d", "e"]
    assert len(behaviour.requests_seen) == 3
    assert all(q["limit"] == ["250"] for q in behaviour.requests_seen)
    # The first request must carry no cursor; every later one must carry the
    # cursor the previous response gave.
    assert "cursor" not in behaviour.requests_seen[0]
    assert [q["cursor"] for q in behaviour.requests_seen[1:]] == [["1"], ["2"]]


def test_an_empty_api_is_not_an_error(serve: object) -> None:
    url = serve(Behaviour(pages=[[]]))  # type: ignore[operator]
    assert list(iter_campaigns(url, API_KEY, session=make_session())) == []


def test_rate_limiting_is_retried_and_pagination_continues(serve: object) -> None:
    """The whole reason this client is not a bare `requests.get`.

    `acquisition_campaign_id` is the only column joining the two simulated
    source systems. A 429 that is not retried empties the cross-domain mart, and
    the API serves 429s on purpose.
    """
    behaviour = Behaviour(pages=[["a"], ["b"]], rate_limit_first=3)
    url = serve(behaviour)  # type: ignore[operator]

    campaigns = list(iter_campaigns(url, API_KEY, session=make_session()))

    assert [c["campaign_id"] for c in campaigns] == ["a", "b"]
    assert behaviour.rate_limited == 3


def test_a_wrong_key_raises_rather_than_returning_nothing(serve: object) -> None:
    """Silent emptiness would look exactly like 'no campaigns yet'."""
    url = serve(Behaviour(pages=[["a"]]))  # type: ignore[operator]
    with pytest.raises(requests.HTTPError):
        list(iter_campaigns(url, "wrong-key", session=make_session()))


def test_retries_eventually_give_up(serve: object) -> None:
    """A server that is down stays down; the caller must hear about it."""
    behaviour = Behaviour(pages=[["a"]], rate_limit_first=99)
    url = serve(behaviour)  # type: ignore[operator]
    with pytest.raises(requests.RequestException):
        list(iter_campaigns(url, API_KEY, session=make_session(total_retries=2)))
