import asyncio

import httpx
import pytest

from server import create_server, http_middleware
from services.bus import Bus
from tools.auth import SharedTokenVerifier

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "tmuxbus-test", "version": "1"},
    },
}


def _initialize_status(
    bus: Bus, origin: str | None, token: str | None = None, allowed_origins: str = ""
) -> int:
    async def scenario() -> int:
        app = create_server(bus, token).http_app(
            path="/mcp", stateless_http=True, middleware=http_middleware(token, allowed_origins)
        )
        headers = {"Accept": "application/json, text/event-stream"}
        if origin is not None:
            headers["Origin"] = origin
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client:
                response = await client.post("/mcp", json=_INITIALIZE, headers=headers)
                return response.status_code

    return asyncio.run(scenario())


def test_bearer_verifier_rejects_missing_wrong_and_unicode_tokens() -> None:
    async def scenario() -> None:
        verifier = SharedTokenVerifier("test-only-token")
        assert await verifier.verify_token("") is None
        assert await verifier.verify_token("wrong") is None
        assert await verifier.verify_token("токен") is None
        verified = await verifier.verify_token("test-only-token")
        assert verified is not None
        assert verified.client_id == "tmuxbus-owner"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("origin", "status"),
    [
        (None, 200),
        ("http://127.0.0.1:8767", 200),
        ("http://localhost:6274", 200),
        ("http://[::1]:8767", 200),
        ("http://rebound.example:8767", 403),
        ("http://localhost.rebound.example", 403),
        ("null", 403),
    ],
    ids=["agent", "ipv4", "localhost", "ipv6", "other-site", "lookalike", "opaque"],
)
def test_server_without_token_refuses_browser_requests_from_other_sites(
    bus: Bus, origin: str | None, status: int
) -> None:
    assert _initialize_status(bus, origin) == status


def test_listed_origins_and_bearer_token_admit_other_sites(bus: Bus) -> None:
    listed = " https://app.example.com/ ,"
    assert _initialize_status(bus, "https://app.example.com", allowed_origins=listed) == 200
    assert _initialize_status(bus, "https://other.example.com", allowed_origins=listed) == 403
    assert _initialize_status(bus, "https://app.example.com", token="test-only-token") == 200
