"""An MCP client running on its own event loop in a background thread.

On Windows the API runs on the selector event loop when DATABASE_URL is set (psycopg's
async driver needs it), and that loop can't start subprocesses, so it can't launch
horilla-mcp over stdio. This wrapper runs the stdio client on a Proactor loop in a thread
of its own and hands each call over to it; the API awaits the result on its own loop.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import sys
import threading
from typing import Any

from mcp import Client


def needs_own_loop(transport: Any) -> bool:
    """True when `transport` starts a subprocess and the running loop can't do that."""
    from mcp import StdioServerParameters

    if sys.platform != "win32" or not isinstance(transport, StdioServerParameters):
        return False
    return not isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop)


class ThreadedClient:
    """`async with ThreadedClient(transport) as mcp:` works like `async with Client(...)`
    for the calls the ToolBox makes: list_tools and call_tool."""

    def __init__(self, transport: Any):
        self.transport = transport
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._client: Client | None = None
        self._stop: asyncio.Event | None = None
        self._main: concurrent.futures.Future | None = None

    async def _serve(self, ready: concurrent.futures.Future) -> None:
        # The client is entered and exited in this one task, as anyio requires; calls run
        # as separate tasks on the same loop.
        try:
            async with Client(self.transport) as client:
                self._client = client
                self._stop = asyncio.Event()
                ready.set_result(None)
                await self._stop.wait()
        except BaseException as e:
            if not ready.done():
                ready.set_exception(e)
                return
            raise

    async def __aenter__(self) -> ThreadedClient:
        self._loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="mcp-client", daemon=True)
        self._thread.start()
        ready: concurrent.futures.Future = concurrent.futures.Future()
        self._main = asyncio.run_coroutine_threadsafe(self._serve(ready), self._loop)
        try:
            await asyncio.wrap_future(ready)
        except BaseException:
            self._shutdown()
            raise
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._stop is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._main is not None:
            try:
                await asyncio.wait_for(asyncio.wrap_future(self._main), timeout=10)
            except Exception:
                pass  # the server process is gone either way once the loop stops
        self._shutdown()

    def _shutdown(self) -> None:
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=10)
        if not self._loop.is_running():
            self._loop.close()
        self._loop = None

    async def _on_thread(self, coro) -> Any:
        assert self._loop is not None, "use `async with ThreadedClient(...)`"
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, self._loop))

    async def list_tools(self, *args: Any, **kwargs: Any) -> Any:
        return await self._on_thread(self._client.list_tools(*args, **kwargs))

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, *,
                        meta: dict[str, Any] | None = None) -> Any:
        return await self._on_thread(self._client.call_tool(name, arguments, meta=meta))
