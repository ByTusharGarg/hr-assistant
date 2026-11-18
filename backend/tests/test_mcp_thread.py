"""horilla-mcp over stdio from a loop that can't start subprocesses (Windows' selector loop,
which the API uses with Postgres). Starts the real horilla-mcp in delegated mode; no
Horilla is needed for listing tools or for refusing a call that carries no user."""

from __future__ import annotations

import asyncio
import shutil
import sys

import pytest
from mcp import StdioServerParameters

from hr_assistant.config import Settings
from hr_assistant.mcp_thread import ThreadedClient, needs_own_loop

COMMAND = Settings().mcp_command
pytestmark = pytest.mark.skipif(shutil.which(COMMAND) is None, reason="horilla-mcp isn't installed")


def run_on_selector_loop(coro):
    loop = asyncio.SelectorEventLoop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_stdio_server_works_from_the_selector_loop():
    params = StdioServerParameters(command=COMMAND, env={
        "HORILLA_URL": "http://127.0.0.1:9", "HORILLA_MCP_DELEGATED": "1"})

    async def scenario():
        assert needs_own_loop(params) == (sys.platform == "win32")
        async with ThreadedClient(params) as mcp:
            tools = (await mcp.list_tools()).tools
            # Two calls at once, both handed to the client's own loop.
            refused, _ = await asyncio.gather(mcp.call_tool("get_my_leave_balance", {}),
                                              mcp.call_tool("list_holidays", {}))
        return {t.name for t in tools}, refused

    names, refused = run_on_selector_loop(scenario())
    assert {"apply_leave", "get_my_leave_balance", "list_holidays"} <= names
    assert refused.is_error and "No Horilla user" in refused.content[0].text
