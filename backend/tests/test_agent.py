"""Offline tests: a scripted fake Claude and a fake MCP session drive the real LangGraph agent."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hr_assistant.agent import Agent
from hr_assistant.config import BACKEND_DIR, Settings
from hr_assistant.handbook import KeywordRetriever, chunk_markdown
from hr_assistant.tools import ToolBox

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def text(t):
    return {"type": "text", "text": t}


def tool_use(id_, name, input_):
    return {"type": "tool_use", "id": id_, "name": name, "input": input_}


class FakeModel:
    """Returns scripted assistant turns and records what it was sent."""

    def __init__(self, *turns):
        self.turns = list(turns)
        self.seen: list[list[dict]] = []
        self.model_ids: list[str | None] = []

    async def __call__(self, system, messages, tools, emit, model_id=None):
        self.seen.append(json.loads(json.dumps(messages)))
        self.model_ids.append(model_id)
        content = self.turns.pop(0)
        for block in content:
            if block["type"] == "text":
                emit({"type": "text", "text": block["text"]})
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        return {"content": content, "stop_reason": stop}


class FakeMCP:
    def __init__(self, responses=None):
        self.calls = []
        self.metas = []
        self.responses = responses or {}  # tool name -> result text

    async def list_tools(self):
        def tool(name, read_only):
            return SimpleNamespace(name=name, description=name, input_schema={"type": "object"},
                                   annotations=SimpleNamespace(read_only_hint=read_only))
        return SimpleNamespace(tools=[tool("get_my_leave_balance", True), tool("apply_leave", False)])

    async def call_tool(self, name, arguments=None, meta=None):
        self.calls.append((name, arguments))
        self.metas.append(meta)
        text = self.responses.get(name, f'{{"tool": "{name}", "ok": true}}')
        return SimpleNamespace(content=[SimpleNamespace(text=text)], is_error=False)


@pytest.fixture
def retriever():
    return KeywordRetriever.from_file(BACKEND_DIR / "data" / "handbook.md")


async def make_agent(model, retriever):
    mcp = FakeMCP()
    toolbox = await ToolBox(mcp, retriever).load()
    return Agent(model, toolbox, Settings()), mcp


async def collect(events):
    return [e async for e in events]


# ---- handbook ---------------------------------------------------------------


def test_handbook_chunks_by_subsection():
    chunks = chunk_markdown("# T\n## Leave\n### Sick leave\nTen days.\n### Carry forward\nUp to 10.\n## Notice\n60 days.")
    assert [c.id for c in chunks] == ["leave-sick-leave", "leave-carry-forward", "notice"]


def test_retriever_finds_carry_forward(retriever):
    hits = retriever.search("can I carry forward my unused leave to next year?")
    assert hits[0].id == "leave-carry-forward"


def test_retriever_finds_medical_certificate_rule(retriever):
    assert retriever.search("do I need a medical certificate for sick leave")[0].id == "leave-sick-leave"


# ---- agent graph ------------------------------------------------------------


async def test_read_only_tools_run_without_confirmation(retriever):
    model = FakeModel(
        [text("Checking."), tool_use("t1", "get_my_leave_balance", {}),
         tool_use("t2", "search_handbook", {"query": "carry forward"})],
        [text("You have 4 casual days [leave-carry-forward].")],
    )
    agent, mcp = await make_agent(model, retriever)
    events = await collect(agent.chat("th1", "How much leave do I have?"))
    types = [e["type"] for e in events]
    assert "confirm" not in types and types[-1] == "done"
    assert mcp.calls == [("get_my_leave_balance", {})]
    # both tool results went back to Claude in one user message, in call order
    results = model.seen[1][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert "leave-carry-forward" in results[1]["content"]
    assert "".join(e["text"] for e in events if e["type"] == "text").endswith("[leave-carry-forward].")


async def test_write_tool_waits_for_approval_then_runs(retriever):
    apply = tool_use("t1", "apply_leave", {"leave_type_id": 1, "start_date": "2026-12-15"})
    model = FakeModel([apply], [text("Applied.")])
    agent, mcp = await make_agent(model, retriever)

    events = await collect(agent.chat("th2", "Apply casual leave on 15 Dec"))
    confirm = next(e for e in events if e["type"] == "confirm")
    assert confirm["actions"] == [{"id": "t1", "name": "apply_leave", "input": apply["input"]}]
    assert mcp.calls == []  # nothing ran yet
    assert await agent.pending_confirmation("th2")

    events = await collect(agent.confirm("th2", approved=True))
    assert mcp.calls == [("apply_leave", apply["input"])]
    assert [e["type"] for e in events][-2:] == ["text", "done"]
    assert not await agent.pending_confirmation("th2")


async def test_declined_action_is_not_run_and_claude_is_told(retriever):
    model = FakeModel([tool_use("t1", "apply_leave", {"leave_type_id": 1, "start_date": "2026-12-15"})],
                      [text("OK, I won't apply.")])
    agent, mcp = await make_agent(model, retriever)
    await collect(agent.chat("th3", "Apply leave"))
    events = await collect(agent.confirm("th3", approved=False))
    assert mcp.calls == []
    assert any(e["type"] == "tool_skipped" for e in events)
    result = model.seen[1][-1]["content"][0]
    assert result["is_error"] is True and "declined" in result["content"]


async def test_new_message_while_pending_declines_the_action(retriever):
    model = FakeModel([tool_use("t1", "apply_leave", {"leave_type_id": 1, "start_date": "2026-12-15"})],
                      [text("Cancelled.")], [text("Diwali is on ...")])
    agent, mcp = await make_agent(model, retriever)
    await collect(agent.chat("th4", "Apply leave"))
    await collect(agent.chat("th4", "Actually, when is Diwali?"))
    assert mcp.calls == []
    history = model.seen[2]
    # history stays valid: tool_use, its (declined) result, the reply, then the new question
    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant", "user"]


async def test_confirm_without_pending_action(retriever):
    agent, _ = await make_agent(FakeModel(), retriever)
    events = await collect(agent.confirm("nothing", approved=True))
    assert events[1]["type"] == "error"


async def test_unexpected_failure_becomes_error_event(retriever):
    async def broken(*_, **__):
        raise RuntimeError("boom")
    agent, _ = await make_agent(broken, retriever)
    events = await collect(agent.chat("th6", "hi"))
    assert [e["type"] for e in events] == ["thread", "error", "done"]


async def test_step_limit_stops_runaway_loops(retriever):
    loop_turn = [tool_use("t", "get_my_leave_balance", {})]
    model = FakeModel(*([loop_turn] * 20))
    agent, mcp = await make_agent(model, retriever)
    events = await collect(agent.chat("th5", "loop"))
    assert events[-2]["type"] == "error" and len(mcp.calls) == Settings().max_agent_steps


# ---- tools against the real horilla-mcp server (in process) ------------------


async def test_toolbox_classifies_real_horilla_tools(retriever):
    from horilla_mcp import server
    from mcp import Client

    async with Client(server.mcp) as client:
        toolbox = await ToolBox(client, retriever).load()
    assert {"apply_leave", "approve_leave_request", "reject_leave_request",
            "clock_in", "clock_out"} == toolbox.needs_confirmation
    assert {"search_handbook", "get_my_profile", "list_holidays"} <= toolbox.names
    assert all(d["eager_input_streaming"] for d in toolbox.definitions)




async def test_model_id_is_used_per_message_and_for_the_confirmed_continuation(retriever):
    model = FakeModel([text("Hi")], [tool_use("t1", "apply_leave", {"leave_type_id": 1, "start_date": "2026-12-15"})],
                      [text("Applied.")])
    agent, _ = await make_agent(model, retriever)
    await collect(agent.chat("th7", "hello", model_id="claude-opus-5-5"))
    await collect(agent.chat("th7", "apply", model_id="gpt"))
    await collect(agent.confirm("th7", approved=True))
    assert model.model_ids == ["claude-opus-5-5", "gpt", "gpt"]


async def test_slips_name_what_the_ids_refer_to(retriever):
    from hr_assistant.agent import Labels

    balance = json.dumps({"count": 1, "results": [
        {"id": 46, "leave_type_id": {"id": 2, "name": "Casual Leave", "icon": None}, "available_days": 1.0}]})
    model = FakeModel([tool_use("b1", "get_my_leave_balance", {})],
                      [tool_use("a1", "apply_leave", {"leave_type_id": 2, "start_date": "2026-12-15"})])
    mcp = FakeMCP({"get_my_leave_balance": balance})
    agent = Agent(model, await ToolBox(mcp, retriever).load(), Settings())
    events = await collect(agent.chat("t1", "apply casual leave on 15 Dec"))
    confirm = next(e for e in events if e["type"] == "confirm")
    assert confirm["actions"][0]["labels"] == {"leave_type_id": "Casual Leave"}
    # ...and the reloaded conversation shows the same name on its slip.
    slip = (await agent.history("t1"))["turns"][1]["parts"][-1]
    assert slip["status"] == "pending" and slip["labels"] == {"leave_type_id": "Casual Leave"}

    labels = Labels()
    labels.learn(json.dumps({"results": [{"id": 117, "employee_id": {"id": 8, "full_name": "Emma Lee"},
                                          "leave_type_id": {"id": 1, "name": "Sick Leave"},
                                          "start_date": "2026-11-28", "end_date": "2026-11-29"}]}))
    labels.learn("not json")
    assert labels.for_input({"leave_request_id": 117}) == {"leave_request_id": "Emma Lee: Sick Leave, 2026-11-28 to 2026-11-29"}
    assert labels.for_input({"leave_request_id": 5}) == {}
