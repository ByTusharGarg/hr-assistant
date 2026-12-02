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
from hr_assistant.llm import (
    ModelError,
    ModelRouter,
    _anthropic_messages,
    call_gemini,
    to_anthropic_turn,
    to_gemini_contents,
    to_openai_messages,
)
from hr_assistant.model_discovery import fetch_provider_models, sync_available_models
from hr_assistant.models import ModelEntry, SettingsError, SettingsStore
from hr_assistant.storage import MemoryStorage
from hr_assistant.tools import ToolBox

from test_agent import FakeMCP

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


def test_local_models_get_a_long_timeout():
    from hr_assistant.llm import LOCAL_TIMEOUT, _make_aisuite_client

    assert _make_aisuite_client("ollama", {"base_url": "http://127.0.0.1:11434"}).provider_configs == {
        "ollama": {"base_url": "http://127.0.0.1:11434", "timeout": LOCAL_TIMEOUT}}
    assert "timeout" not in _make_aisuite_client("openai", {"api_key": "sk-x"}).provider_configs["openai"]


# ---- live model discovery ---------------------------------------------------------


async def test_fetch_provider_models_filters_and_ranks():
    def gemini_handler(req):
        assert req.headers["x-goog-api-key"] == "gem-k"
        return httpx.Response(200, json={"models": [
            {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
            {"name": "models/gemini-2.5-flash-preview-tts", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.5-flash-lite", "displayName": "Gemini 3.5 Flash Lite", "supportedGenerationMethods": ["generateContent"]},
        ]})

    gem = await fetch_provider_models("gemini", {"api_key": "gem-k"}, transport=httpx.MockTransport(gemini_handler))
    assert [m.model for m in gem] == ["gemini-3.5-flash-lite", "gemini-2.5-pro"]
    assert gem[0].label == "Gemini 3.5 Flash Lite"

    def anthropic_handler(req):
        assert req.headers["x-api-key"] == "ant-k"
        return httpx.Response(200, json={"data": [{"id": "claude-sonnet-4-6", "display_name": "Claude Sonnet 4.6"}]})

    ant = await fetch_provider_models("anthropic", {"api_key": "ant-k"}, transport=httpx.MockTransport(anthropic_handler))
    assert [(m.model, m.effort) for m in ant] == [("claude-sonnet-4-6", "medium")]

    def openai_handler(req):
        return httpx.Response(200, json={"data": [
            {"id": "text-embedding-3-small"}, {"id": "whisper-1"}, {"id": "gpt-5"},
        ]})

    oai = await fetch_provider_models("openai", {"api_key": "oai-k"}, transport=httpx.MockTransport(openai_handler))
    assert [m.model for m in oai] == ["gpt-5"]

    def ollama_handler(req):
        return httpx.Response(200, json={"models": [{"name": "nomic-embed-text"}, {"name": "qwen3.5:4b"}]})

    oll = await fetch_provider_models("ollama", {}, transport=httpx.MockTransport(ollama_handler))
    assert [m.model for m in oll] == ["qwen3.5:4b"]


async def test_sync_available_models_auto_updates_default_and_handles_errors(store):
    store.update({
        "providers": {"gemini": {"api_key": "gem-k"}},
        "models": store.public()["models"],
        "default_model": "claude-opus-5-5",
    })

    async def fake_fetch(provider, cfg):
        if provider == "gemini":
            return [ModelEntry("gemini-gemini-3-5-flash-lite", "Gemini 3.5 Flash Lite", "gemini", "gemini-3.5-flash-lite")]
        return []

    pub, warns = await sync_available_models(store, fetcher=fake_fetch)
    assert warns == []
    assert [m["model"] for m in pub["models"]] == ["gemini-3.5-flash-lite"]
    assert pub["default_model"] == "gemini-gemini-3-5-flash-lite"

    async def failing_fetch(provider, cfg):
        raise httpx.ConnectError("offline")

    pub2, warns2 = await sync_available_models(store, fetcher=failing_fetch)
    assert len(warns2) == 1 and "Google Gemini" in warns2[0]
    assert [m["model"] for m in pub2["models"]] == ["gemini-3.5-flash-lite"]


async def test_put_settings_and_sync_endpoint_update_models(tmp_path):
    from test_auth import FakeHorilla, make_toolbox

    calls = []

    async def fake_fetch(provider, cfg):
        calls.append(provider)
        if provider == "gemini":
            return [ModelEntry("gemini-gemini-3-5-flash-lite", "Gemini 3.5 Flash Lite", "gemini", "gemini-3.5-flash-lite")]
        return []

    app = create_app(
        Settings(),
        storage=MemoryStorage(),
        horilla=FakeHorilla(),
        toolbox=await make_toolbox(FakeMCP()),
        model=lambda *a, **kw: None,
        store=SettingsStore(tmp_path / "settings.json"),
        model_fetcher=fake_fetch,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            admin = {"Authorization": "Bearer " + (await client.post("/api/auth/login", json={"username": "admin", "password": "Horilla@Demo1"})).json()["token"]}
            emma = {"Authorization": "Bearer " + (await client.post("/api/auth/login", json={"username": "emma.lee", "password": "Horilla@Demo1"})).json()["token"]}
            saved = (await client.put("/api/settings", headers=admin, json={
                "providers": {"gemini": {"api_key": "gem-real-key"}},
                "models": [{"id": "claude-opus-5-5", "label": "Claude Opus 5.5", "provider": "anthropic", "model": "claude-opus-5-5"}],
                "default_model": "claude-opus-5-5",
            })).json()
            assert calls == ["gemini"]
            assert [m["model"] for m in saved["models"]] == ["gemini-3.5-flash-lite"]
            assert saved["default_model"] == "gemini-gemini-3-5-flash-lite"

            assert (await client.post("/api/settings/sync", headers=emma)).status_code == 403
            synced = (await client.post("/api/settings/sync", headers=admin)).json()
            assert synced["warnings"] == [] and [m["model"] for m in synced["models"]] == ["gemini-3.5-flash-lite"]


async def test_fetch_gemini_drops_restricted_404_models():
    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-4-argon", "displayName": "Gemini 4 Argon", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-4-carbon", "displayName": "Gemini 4 Carbon", "supportedGenerationMethods": ["generateContent"]},
            ]})
        if "gemini-4-argon:generateContent" in str(req.url):
            return httpx.Response(404, json={"error": {"code": 404, "message": "no longer available to new users"}})
        return httpx.Response(200, json={"candidates": []})

    models = await fetch_provider_models("gemini", {"api_key": "k"}, transport=httpx.MockTransport(handler))
    assert [m.model for m in models] == ["gemini-4-carbon"]


async def test_gemini_preserves_thought_signature_and_strips_for_claude():
    sig = b"sig-bytes-123"

    class FakeGeminiClient:
        def __init__(self):
            self.calls = []
            self.aio = NS(models=self)

        async def generate_content_stream(self, model, contents, config=None):
            self.calls.append((model, contents, config))

            async def gen():
                yield NS(candidates=[NS(finish_reason=None, content=NS(parts=[
                    NS(thought=True, text="thinking", thought_signature=None),
                    NS(thought=False, text="Checking ", thought_signature=None, function_call=None),
                    NS(thought=False, text=None, thought_signature=sig,
                       function_call=NS(id="fc_1", name="search_handbook", args={"query": "carry forward"})),
                ]))])
                yield NS(candidates=[NS(finish_reason="STOP", content=NS(parts=[]))])

            return gen()

    fake = FakeGeminiClient()
    entry = NS(id="gem", label="Gemini", provider="gemini", model="gemini-3.5-flash-lite", effort=None)
    events = []
    turn = await call_gemini(fake, entry, "SYS", [{"role": "user", "content": "carry forward?"}],
                             [{"name": "search_handbook", "description": "Search", "input_schema": {"type": "object"}}],
                             events.append)
    assert turn["stop_reason"] == "tool_use"
    tool_block = next(b for b in turn["content"] if b["type"] == "tool_use")
    assert tool_block["_thought_signature"]

    # Round-tripping history back to Gemini restores the exact thought_signature bytes on function_call.
    msgs = [
        {"role": "user", "content": "carry forward?"},
        {"role": "assistant", "content": turn["content"]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_block["id"], "content": "Up to 10 days."}]},
    ]
    gem_contents = to_gemini_contents(msgs)
    model_parts = gem_contents[1].parts
    fc_part = next(p for p in model_parts if p.function_call is not None)
    assert fc_part.thought_signature == sig

    # Switching back to Claude strips Gemini-internal keys and Gemini thought blocks.
    claude_msgs = _anthropic_messages(msgs)
    assert "thought_signature" not in json.dumps(claude_msgs)
    assert "_gemini_thought" not in json.dumps(claude_msgs)
