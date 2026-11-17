"""Model settings, provider routing and history conversion for non-Claude providers."""

from __future__ import annotations

import json
from types import SimpleNamespace as NS

import httpx
import pytest

from hr_assistant.agent import Agent
from hr_assistant.api import create_app
from hr_assistant.config import BACKEND_DIR, Settings
from hr_assistant.handbook import KeywordRetriever
from hr_assistant.llm import ModelError, ModelRouter, to_anthropic_turn, to_openai_messages
from hr_assistant.models import SettingsError, SettingsStore
from hr_assistant.tools import ToolBox

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def no_env_keys(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "settings.json")


MODELS = [
    {"id": "opus", "label": "Claude Opus 5.5", "provider": "anthropic", "model": "claude-opus-5-5", "effort": "high"},
    {"id": "gpt", "label": "GPT", "provider": "openai", "model": "gpt-5"},
    {"id": "llama", "label": "Llama (local)", "provider": "ollama", "model": "llama3.3"},
]


# ---- settings store ------------------------------------------------------------


def test_defaults_offer_claude_models(store):
    pub = store.public()
    assert pub["default_model"] == "claude-opus-5-5"
    assert [m["id"] for m in pub["models"]] == ["claude-opus-5-5", "claude-sonnet-5-5"]
    assert not any(m["available"] for m in pub["models"])  # no key yet


def test_keys_are_stored_but_never_returned(store, tmp_path):
    secret = "sk-ant-secret-1234"
    pub = store.update({"providers": {"anthropic": {"api_key": secret}}, "models": MODELS, "default_model": "gpt"})
    assert secret not in json.dumps(pub)
    anth = next(p for p in pub["providers"] if p["key"] == "anthropic")
    assert anth["key_source"] == "settings" and anth["key_hint"] == "1234" and anth["configured"]
    # persisted, and reloaded by a new store
    assert SettingsStore(tmp_path / "settings.json").provider_config("anthropic") == {"api_key": secret}
    # null keeps the key, "" removes it
    store.update({"providers": {"anthropic": {"api_key": None}}, "models": MODELS})
    assert store.provider_config("anthropic") == {"api_key": secret}
    store.update({"providers": {"anthropic": {"api_key": ""}}, "models": MODELS})
    assert store.provider_config("anthropic") == {}


def test_env_key_counts_as_configured(store, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
    store.update({"models": MODELS})
    pub = store.public()
    assert next(p for p in pub["providers"] if p["key"] == "openai")["key_source"] == "env"
    assert {m["id"]: m["available"] for m in pub["models"]} == {"opus": False, "gpt": True, "llama": True}


@pytest.mark.parametrize("payload, message", [
    ({"models": []}, "at least one model"),
    ({"models": [{"provider": "nope", "model": "x"}]}, "Unknown provider"),
    ({"models": [MODELS[0], MODELS[0]]}, "share the id"),
    ({"models": MODELS, "default_model": "missing"}, "default model"),
    ({"providers": {"openai": {"base_url": "ftp://x"}}, "models": MODELS}, "base URL"),
])
def test_invalid_settings_are_rejected(store, payload, message):
    with pytest.raises(SettingsError, match=message):
        store.update(payload)


def test_effort_only_kept_for_claude(store):
    store.update({"models": [MODELS[0], {**MODELS[1], "effort": "high"}]})
    assert [m.effort for m in store.models()] == ["high", None]


# ---- history conversion ----------------------------------------------------------


HISTORY = [
    {"role": "user", "content": [{"type": "text", "text": "(Today's date: 2026-11-17)"}, {"type": "text", "text": "Leave?"}]},
    {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "...", "signature": "sig"},
        {"type": "text", "text": "Checking."},
        {"type": "tool_use", "id": "toolu_1", "name": "get_my_leave_balance", "input": {}},
    ]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": '{"casual": 8}'}]},
    {"role": "assistant", "content": [{"type": "text", "text": "8 days."}]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "is_error": True,
                                  "content": "The user declined this action."}, {"type": "text", "text": "ok"}]},
]


def test_history_converts_to_openai_messages():
    out = to_openai_messages("SYS", HISTORY)
    assert out[0] == {"role": "system", "content": "SYS"}
    assert out[1] == {"role": "user", "content": "(Today's date: 2026-11-17)\nLeave?"}
    assert out[2] == {"role": "assistant", "content": "Checking.", "tool_calls": [
        {"id": "toolu_1", "type": "function", "function": {"name": "get_my_leave_balance", "arguments": "{}"}}]}
    assert out[3] == {"role": "tool", "tool_call_id": "toolu_1", "content": '{"casual": 8}'}
    assert out[4] == {"role": "assistant", "content": "8 days."}
    assert out[5] == {"role": "tool", "tool_call_id": "x", "content": "Error: The user declined this action."}
    assert out[6] == {"role": "user", "content": "ok"}
    assert "thinking" not in json.dumps(out)


def test_reply_converts_back_to_content_blocks():
    turn = to_anthropic_turn("Applying.", [{"id": "call.9", "name": "apply_leave", "arguments": '{"leave_type_id": 1}'},
                                           {"id": None, "name": "list_holidays", "arguments": "not json"}], "tool_calls")
    assert turn["stop_reason"] == "tool_use"
    text, a, b = turn["content"]
    assert text == {"type": "text", "text": "Applying."}
    assert a == {"type": "tool_use", "id": "call_9", "name": "apply_leave", "input": {"leave_type_id": 1}}
    assert b["id"].startswith("call_") and b["input"] == {"_invalid_arguments": "not json"}
    assert to_anthropic_turn("", [], "length") == {
        "content": [{"type": "text", "text": "(The model returned an empty response.)"}], "stop_reason": "max_tokens"}


# ---- router with fake provider clients --------------------------------------------


def chunk(content=None, tool_calls=None, finish=None):
    return NS(choices=[NS(delta=NS(content=content, tool_calls=tool_calls), finish_reason=finish)])


def tc(index, id=None, name=None, args=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=args))


class FakeAISuite:
    """Stands in for aisuite.Client: chat.completions.acreate(...)."""

    def __init__(self, chunks=None, stream_error=None, response=None):
        self.calls = []
        self.chunks, self.stream_error, self.response = chunks or [], stream_error, response
        self.chat = NS(completions=self)

    async def acreate(self, model, messages, tools=None, stream=False):
        self.calls.append({"model": model, "messages": messages, "tools": tools, "stream": stream})
        if not stream:
            return self.response
        if self.stream_error:
            raise self.stream_error

        async def gen():
            for c in self.chunks:
                yield c
        return gen()


def router_with(store, fake, made=None):
    def make(provider, cfg):
        if made is not None:
            made.append((provider, cfg))
        return fake
    return ModelRouter(store, Settings(), anthropic_client=lambda cfg: pytest.fail("Claude called"), aisuite_client=make)


async def test_router_streams_text_and_tool_calls_from_aisuite(store):
    store.update({"providers": {"openai": {"api_key": "sk-o", "base_url": "https://proxy.example/v1"}}, "models": MODELS})
    fake = FakeAISuite([
        chunk("Let me "), chunk("check."),
        chunk(tool_calls=[tc(0, "call_a", "get_my_leave_balance", "")]),
        chunk(tool_calls=[tc(0, args="{}")]),
        chunk(tool_calls=[tc(1, "call_b", "search_handbook", '{"query": ')]),
        chunk(tool_calls=[tc(1, args='"carry"}')]),
        chunk(finish="tool_calls"),
    ])
    made, events = [], []
    turn = await router_with(store, fake, made)("SYS", HISTORY[:1], [{"name": "t", "input_schema": {}}], events.append, "gpt")
    assert made == [("openai", {"api_key": "sk-o", "base_url": "https://proxy.example/v1"})]
    assert fake.calls[0]["model"] == "openai:gpt-5" and fake.calls[0]["stream"]
    assert fake.calls[0]["tools"] == [{"type": "function", "function": {"name": "t", "description": "", "parameters": {}}}]
    assert events[0] == {"type": "model", "model_id": "gpt", "label": "GPT"}
    assert [e["text"] for e in events if e["type"] == "text"] == ["Let me ", "check."]
    assert turn["stop_reason"] == "tool_use"
    assert [b.get("input") for b in turn["content"]] == [None, {}, {"query": "carry"}]


async def test_router_falls_back_to_non_streaming(store):
    store.update({"models": MODELS})
    response = NS(choices=[NS(finish_reason="stop", message=NS(content="Hello from Llama", tool_calls=None))])
    fake = FakeAISuite(stream_error=RuntimeError("OllamaProvider does not support streaming chat completions."),
                       response=response)
    events = []
    turn = await router_with(store, fake)("SYS", HISTORY[:1], [], events.append, "llama")
    assert turn == {"content": [{"type": "text", "text": "Hello from Llama"}], "stop_reason": "end_turn"}
    assert [c["stream"] for c in fake.calls] == [True, False]


async def test_router_errors_are_readable(store):
    store.update({"models": MODELS})
    router = router_with(store, FakeAISuite(stream_error=RuntimeError("401 invalid api key\ntrace...")))
    with pytest.raises(ModelError, match="no API key"):
        await router("SYS", HISTORY[:1], [], lambda e: None, "gpt")  # openai not configured
    with pytest.raises(ModelError, match="isn't configured"):
        await router("SYS", HISTORY[:1], [], lambda e: None, "deleted-model")
    store.update({"providers": {"openai": {"api_key": "sk-x"}}, "models": MODELS})
    with pytest.raises(ModelError, match=r"OpenAI error \(gpt-5\): 401 invalid api key$"):
        await router("SYS", HISTORY[:1], [], lambda e: None, "gpt")


async def test_router_uses_claude_client_for_anthropic(store):
    store.update({"providers": {"anthropic": {"api_key": "sk-ant-1234567"}}, "models": MODELS})
    made = []
    router = ModelRouter(store, Settings(), anthropic_client=lambda cfg: made.append(cfg) or "client",
                         aisuite_client=lambda *a: pytest.fail("aisuite called"))
    assert router._client("anthropic", store.provider_config("anthropic")) == "client"
    assert made == [{"api_key": "sk-ant-1234567"}]


async def test_unknown_model_becomes_chat_error(store):
    store.update({"models": MODELS})
    retriever = KeywordRetriever.from_file(BACKEND_DIR / "data" / "handbook.md")

    class NoMCP:
        async def list_tools(self):
            return NS(tools=[])
    toolbox = await ToolBox(NoMCP(), retriever).load()
    agent = Agent(router_with(store, FakeAISuite()), toolbox, Settings())
    events = [e async for e in agent.chat("t", "hi", model_id="gone")]
    assert [e["type"] for e in events] == ["thread", "error", "done"]
    assert "isn't configured" in events[1]["message"]


# ---- settings API ----------------------------------------------------------------


async def test_settings_api_round_trip(store):
    app = create_app(Settings(), agent=object(), store=store)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.put("/api/settings", json={"providers": {"openai": {"api_key": "sk-openai-9876"}},
                                                   "models": MODELS, "default_model": "gpt"})
            assert r.status_code == 200 and "sk-openai-9876" not in r.text
            got = (await c.get("/api/settings")).json()
            assert got["default_model"] == "gpt" and got == r.json()
            bad = await c.put("/api/settings", json={"models": []})
            assert bad.status_code == 422 and "at least one model" in bad.json()["detail"]
            assert (await c.get("/api/health")).json() == {"ok": True, "model": "GPT"}
