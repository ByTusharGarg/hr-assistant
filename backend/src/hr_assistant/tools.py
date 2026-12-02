"""The agent's tools: Horilla actions over MCP, plus a local handbook search.

Tools are classified from their MCP annotations. Anything not marked read-only
(apply_leave, approve/reject, clock in/out) needs the user's confirmation, and that
rule is enforced in code by the agent graph, not left to the model.
"""

from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from typing import Any, Protocol

from .handbook import Retriever

# horilla-mcp's _meta keys for running one call as a given user
DELEGATED_TOKEN = "horilla-mcp/access-token"
DELEGATED_EMPLOYEE = "horilla-mcp/employee"

HANDBOOK_TOOL = {
    "name": "search_handbook",
    "description": (
        "Search the company's HR policy handbook (leave rules, carry forward, holidays, "
        "attendance, working hours, approvals, notice period). Returns the most relevant "
        "sections with their ids. Use it for any policy question, and cite the section ids "
        "you relied on."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to look up, in plain words"},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
}


@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False


class MCPSession(Protocol):
    """The part of mcp.Client this module uses (lets tests pass a fake or in-process client)."""

    async def list_tools(self) -> Any: ...
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, *,
                        meta: dict[str, Any] | None = None) -> Any: ...


class ToolBox:
    def __init__(self, mcp: MCPSession, retriever: Retriever):
        self.mcp = mcp
        self.retriever = retriever
        self.definitions: list[dict[str, Any]] = []
        self.needs_confirmation: set[str] = set()

    async def load(self) -> "ToolBox":
        """Fetch the MCP tool list and build Anthropic tool definitions (sorted, so the
        tool prefix is byte-stable and prompt caching keeps working)."""
        mcp_tools = (await self.mcp.list_tools()).tools
        defs = [HANDBOOK_TOOL]
        for t in sorted(mcp_tools, key=lambda t: t.name):
            defs.append({
                "name": t.name,
                "description": t.description or t.name,
                "input_schema": t.input_schema,
            })
            read_only = bool(t.annotations and t.annotations.read_only_hint)
            if not read_only:
                self.needs_confirmation.add(t.name)
        # Stream tool inputs as they're generated; inputs are validated before running
        # (the MCP server validates its own schemas, run() validates search_handbook).
        self.definitions = [{**d, "eager_input_streaming": True} for d in defs]
        return self

    @property
    def names(self) -> set[str]:
        return {d["name"] for d in self.definitions}

    async def run(self, name: str, args: Any, user: dict | None = None) -> ToolOutcome:
        """Run a tool. `user` ({"token", "employee"}) is the signed-in user's Horilla login;
        horilla-mcp runs the call as that user (its delegated mode)."""
        if not isinstance(args, dict):
            return ToolOutcome(f"Tool input must be a JSON object, got {json.dumps(args)}", True)
        if name == "search_handbook":
            query = args.get("query")
            if not isinstance(query, str) or not query.strip():
                return ToolOutcome("search_handbook needs a non-empty 'query' string.", True)
            try:
                hits = self.retriever.search(query, k=3)
                if inspect.isawaitable(hits):
                    hits = await hits
            except Exception as e:
                return ToolOutcome(f"Could not search the handbook: {e}", True)
            if not hits:
                return ToolOutcome("No handbook section matched. Say the handbook doesn't cover it.")
            return ToolOutcome(json.dumps(
                [{"id": c.id, "section": c.section, "text": c.text} for c in hits], indent=1))
        if name not in self.names:
            return ToolOutcome(f"Unknown tool {name!r}.", True)
        def build_meta(creds: dict | None) -> dict[str, Any] | None:
            if not (creds and creds.get("token")):
                return None
            m: dict[str, Any] = {DELEGATED_TOKEN: creds["token"]}
            if creds.get("employee"):
                m[DELEGATED_EMPLOYEE] = creds["employee"]
            return m

        async def call_mcp(creds: dict | None) -> tuple[str, bool] | ToolOutcome:
            try:
                res = await self.mcp.call_tool(name, args, meta=build_meta(creds))
            except Exception as e:  # transport failure, server crash
                return ToolOutcome(f"Could not reach the HR system: {e}", True)
            body = "\n".join(getattr(b, "text", "") for b in res.content) or "(no content)"
            return body, bool(res.is_error)

        first = await call_mcp(user)
        if isinstance(first, ToolOutcome):
            return first
        text, is_error = first
        if is_error and user and user.get("token") and callable(user.get("refresh")) and _is_horilla_auth_error(text):
            old_token = user["token"]
            try:
                refreshed = await user["refresh"](old_token)
            except Exception as e:
                return ToolOutcome(str(e), True)
            if refreshed is None:
                return ToolOutcome("Your Horilla session has ended. Sign in again.", True)
            if refreshed.get("token") and refreshed["token"] != old_token:
                user["token"] = refreshed["token"]
                if refreshed.get("employee"):
                    user["employee"] = refreshed["employee"]
                retry = await call_mcp(user)
                if isinstance(retry, ToolOutcome):
                    return retry
                text, is_error = retry
        return ToolOutcome(text, is_error)


def _is_horilla_auth_error(text: str) -> bool:
    return "The Horilla session has expired" in text or "Horilla returned 401" in text
