import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastmcp import FastMCP
from starlette.middleware import Middleware

from contracts import JsonObject
from services.bus import Bus
from tools import agents, assignments, memory, messages, tasks, workspaces
from tools.auth import BrowserOriginGuard, SharedTokenVerifier
from tools.instructions import INSTRUCTIONS
from version import __version__

logger = logging.getLogger(__name__)


def http_middleware(api_token: str | None = None, allowed_origins: str = "") -> list[Middleware]:
    """Guard the HTTP endpoint against other sites; a required bearer token already does."""
    if api_token:
        return []
    allowed = frozenset(origin.strip() for origin in allowed_origins.split(",") if origin.strip())
    return [Middleware(BrowserOriginGuard, allowed=allowed)]


def create_server(bus: Bus, api_token: str | None = None) -> FastMCP:
    @asynccontextmanager
    async def lifespan(_server: FastMCP) -> AsyncIterator[JsonObject]:
        async def retry_pending() -> None:
            while True:
                try:
                    await asyncio.to_thread(bus.retry_notifications)
                    await asyncio.to_thread(bus.prune_guests)
                except Exception:
                    logger.exception("Background maintenance failed; messages remain in SQLite")
                await asyncio.sleep(5)

        worker = asyncio.create_task(retry_pending())
        if bus.memories.available:
            bus.memories.semantic.start()
        try:
            yield {}
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
            await asyncio.to_thread(bus.memories.semantic.stop)

    server = FastMCP(
        "tmuxbus",
        version=__version__,
        lifespan=lifespan,
        auth=SharedTokenVerifier(api_token) if api_token else None,
        instructions=INSTRUCTIONS,
    )

    assignments.register_tools(server, bus)
    workspaces.register_tools(server, bus)
    agents.register_tools(server, bus)
    messages.register_tools(server, bus)
    tasks.register_tools(server, bus)
    memory.register_tools(server, bus)

    return server
