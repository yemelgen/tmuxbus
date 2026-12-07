"""Run blocking tool handlers away from the server's event loop."""

import asyncio
import functools
from collections.abc import Callable, Coroutine
from typing import Any


def threaded[**P, R](handler: Callable[P, R]) -> Callable[P, Coroutine[Any, Any, R]]:
    """Run a blocking handler in a worker thread, keeping its signature for the tool schema.

    FastMCP 2 calls synchronous tools on the event loop, where a tmux pause, SQLite wait,
    or local model request would stall every connected client.
    """

    @functools.wraps(handler)
    async def run(*args: P.args, **kwargs: P.kwargs) -> R:
        return await asyncio.to_thread(handler, *args, **kwargs)

    return run
