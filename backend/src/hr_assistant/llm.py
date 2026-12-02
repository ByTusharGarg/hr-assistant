"""Model calls, routed per message to the model the user picked.

The conversation history is stored in the Anthropic Messages format (content blocks,
including Claude's thinking blocks) and never rewritten. Claude models are called
with the Anthropic SDK and get that history unchanged. Other providers are called
through aisuite (one OpenAI-style interface over OpenAI, Gemini, Groq, Mistral,
Ollama and more); for them the history is converted to OpenAI chat messages on the
way out, and the reply is converted back to text and tool_use blocks. Thinking
blocks are left out of the converted copy only, so a conversation that comes back
to Claude still has them.
"""

from __future__ import annotations

import base64
import json
import re
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import anthropic

from .config import Settings
from .models import PROVIDERS, ModelEntry, SettingsStore

Emit = Callable[[dict[str, Any]], None]


class ModelError(Exception):
    """A model call failed in a way the user can act on; the message is shown in the chat."""


# ---- Claude (Anthropic SDK) ----------------------------------------------------------


def _anthropic_messages(messages: list[dict]) -> list[dict]:
    """Strip Gemini-only internal fields (keys starting with '_') and Gemini thought blocks."""
    cleaned: list[dict] = []
    for m in messages:
        content = m["content"]
        if not isinstance(content, list):
            cleaned.append(m)
            continue
        blocks = [
            {k: v for k, v in b.items() if not k.startswith("_")}
            for b in content
            if isinstance(b, dict) and not b.get("_gemini_thought")
        ]
        if blocks:
            cleaned.append({**m, "content": blocks})
    return cleaned


async def call_claude(client: anthropic.AsyncAnthropic, entry: ModelEntry, settings: Settings,
                      system: str, messages: list[dict], tools: list[dict], emit: Emit) -> dict:
    clean_messages = _anthropic_messages(messages)
    for attempt in range(3):
        try:
            async with client.beta.messages.stream(
                model=entry.model,
                max_tokens=settings.max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                cache_control={"type": "ephemeral"},  # also cache the growing conversation
                messages=clean_messages,
                tools=tools,
                output_config={"effort": entry.effort or settings.effort},
                # If a safety classifier declines, retry server-side on the recommended model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                async for event in stream:
                    if event.type == "text":
                        emit({"type": "text", "text": event.text})
                final = await stream.get_final_message()
            break
        except ValueError:
            # Tool-input JSON the SDK couldn't parse at all (eager input streaming);
            # nothing was appended, so re-issue the turn. API errors aren't ValueError.
            if attempt == 2:
                raise
            emit({"type": "retry"})
    return {"content": [b.to_dict() for b in final.content], "stop_reason": final.stop_reason}


# ---- Gemini (google-genai SDK, preserves thought_signature for tool calls) -------------


def _b64_encode(raw: bytes | None) -> str | None:
    return base64.b64encode(raw).decode("ascii") if raw else None


def _b64_decode(raw: str | None) -> bytes | None:
    return base64.b64decode(raw) if raw else None


def to_gemini_tools(tools: list[dict]) -> list[Any]:
    from google.genai import types

    if not tools:
        return []
    return [
        types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name=t["name"],
                    description=t.get("description", ""),
                    parameters_json_schema=t["input_schema"],
                )
                for t in tools
            ]
        )
    ]


def to_gemini_contents(messages: list[dict]) -> list[Any]:
    from google.genai import types

    call_names: dict[str, str] = {}
    contents: list[Any] = []
    for m in messages:
        content = m["content"]
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        if m["role"] == "assistant":
            parts = []
            for b in blocks:
                if not isinstance(b, dict):
                    continue
                sig = _b64_decode(b.get("_thought_signature"))
                btype = b.get("type")
                if btype == "thinking" and b.get("_gemini_thought"):
                    parts.append(types.Part(thought=True, text=b.get("thinking", ""), thought_signature=sig))
                elif btype == "text" and b.get("text"):
                    parts.append(types.Part(text=b["text"], thought_signature=sig))
                elif btype == "tool_use":
                    call_names[b["id"]] = b["name"]
                    parts.append(
                        types.Part(
                            function_call=types.FunctionCall(
                                id=b["id"],
                                name=b["name"],
                                args=b.get("input") or {},
                            ),
                            thought_signature=sig,
                        )
                    )
            if parts:
                contents.append(types.Content(role="model", parts=parts))
            continue

        parts = []
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_result":
                result = _text_of(b.get("content", ""))
                payload = {"error": result} if b.get("is_error") else {"result": result}
                parts.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=b["tool_use_id"],
                            name=call_names.get(b["tool_use_id"], ""),
                            response=payload,
                        )
                    )
                )
            elif b.get("type") == "text" and b.get("text"):
                parts.append(types.Part(text=b["text"]))
        if parts:
            contents.append(types.Content(role="user", parts=parts))
    return contents


async def call_gemini(client: Any, entry: ModelEntry, system: str, messages: list[dict],
                      tools: list[dict], emit: Emit) -> dict:
    from google.genai import types

    config = types.GenerateContentConfig(
        system_instruction=system,
        tools=to_gemini_tools(tools) or None,
    )
    stream = await client.aio.models.generate_content_stream(
        model=entry.model,
        contents=to_gemini_contents(messages),
        config=config,
    )
    blocks: list[dict] = []
    finish_reason: str | None = None
    has_tools = False
    async for chunk in stream:
        candidates = getattr(chunk, "candidates", None) or []
        if not candidates:
            continue
        cand = candidates[0]
        fr = getattr(cand, "finish_reason", None)
        if fr is not None:
            finish_reason = str(fr)
        cand_content = getattr(cand, "content", None)
        for part in (getattr(cand_content, "parts", None) or []):
            sig_b64 = _b64_encode(getattr(part, "thought_signature", None))
            if getattr(part, "thought", False):
                thought_text = getattr(part, "text", None) or ""
                if thought_text or sig_b64:
                    if blocks and blocks[-1].get("_gemini_thought") and not sig_b64:
                        blocks[-1]["thinking"] += thought_text
                    else:
                        b: dict[str, Any] = {"type": "thinking", "thinking": thought_text, "_gemini_thought": True}
                        if sig_b64:
                            b["_thought_signature"] = sig_b64
                        blocks.append(b)
                continue
            part_text = getattr(part, "text", None)
            if part_text:
                emit({"type": "text", "text": part_text})
                if blocks and blocks[-1].get("type") == "text" and not sig_b64:
                    blocks[-1]["text"] += part_text
                else:
                    b = {"type": "text", "text": part_text}
                    if sig_b64:
                        b["_thought_signature"] = sig_b64
                    blocks.append(b)
            fc = getattr(part, "function_call", None)
            if fc is not None:
                has_tools = True
                b = {
                    "type": "tool_use",
                    "id": _tool_id(getattr(fc, "id", None)),
                    "name": getattr(fc, "name", None) or "",
                    "input": dict(getattr(fc, "args", None) or {}),
                }
                if sig_b64:
                    b["_thought_signature"] = sig_b64
                blocks.append(b)
    if not blocks:
        blocks.append({"type": "text", "text": "(The model returned an empty response.)"})
    if has_tools:
        stop = "tool_use"
    elif finish_reason and "MAX_TOKENS" in finish_reason:
        stop = "max_tokens"
    else:
        stop = "end_turn"
    return {"content": blocks, "stop_reason": stop}


# ---- other providers (aisuite, OpenAI chat format) ------------------------------------


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [
        {"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                          "parameters": t["input_schema"]}}
        for t in tools
    ]


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    """Anthropic-format history -> OpenAI chat messages. Thinking blocks are dropped
    (other providers can't read them); tool_use/tool_result become tool_calls/tool messages."""
    out: list[dict] = [{"role": "system", "content": system}]
    for m in messages:
        content = m["content"]
        if m["role"] == "assistant":
            blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
            text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
            calls = [
                {"id": b["id"], "type": "function",
                 "function": {"name": b["name"], "arguments": json.dumps(b.get("input") or {})}}
                for b in blocks if b.get("type") == "tool_use"
            ]
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            if text or calls:
                out.append(msg)
            continue
        # user turn: tool results first (they answer the previous assistant turn), then text
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        for b in blocks:
            if b.get("type") == "tool_result":
                result = _text_of(b.get("content", ""))
                if b.get("is_error"):
                    result = f"Error: {result}"
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": result})
        text = "\n".join(b["text"] for b in blocks if b.get("type") == "text")
        if text:
            out.append({"role": "user", "content": text})
    return out


_TOOL_ID = re.compile(r"[^a-zA-Z0-9_-]")


def _tool_id(raw: str | None) -> str:
    """Tool call ids must suit both APIs (Anthropic allows [a-zA-Z0-9_-])."""
    cleaned = _TOOL_ID.sub("_", raw or "")[:64]
    return cleaned or f"call_{uuid.uuid4().hex[:24]}"


def _parse_args(raw: str) -> dict:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"_invalid_arguments": raw}  # the tool's own validation reports the error
    return value if isinstance(value, dict) else {"_invalid_arguments": raw}


def to_anthropic_turn(text: str, calls: list[dict], finish_reason: str | None) -> dict:
    content: list[dict] = []
    if text:
        content.append({"type": "text", "text": text})
    for c in calls:
        content.append({"type": "tool_use", "id": _tool_id(c.get("id")), "name": c.get("name") or "",
                        "input": _parse_args(c.get("arguments") or "")})
    if not content:
        content.append({"type": "text", "text": "(The model returned an empty response.)"})
    if calls:
        stop = "tool_use"
    elif finish_reason == "length":
        stop = "max_tokens"
    else:
        stop = "end_turn"
    return {"content": content, "stop_reason": stop}


async def call_aisuite(client: Any, entry: ModelEntry, system: str, messages: list[dict],
                       tools: list[dict], emit: Emit) -> dict:
    model = f"{entry.provider}:{entry.model}"
    kwargs = {"messages": to_openai_messages(system, messages), "tools": to_openai_tools(tools)}
    text, calls, finish = "", {}, None
    try:
        stream = await client.chat.completions.acreate(model=model, stream=True, **kwargs)
        async for chunk in stream:
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            delta = choice.delta
            if delta is not None and delta.content:
                text += delta.content
                emit({"type": "text", "text": delta.content})
            for tc in (delta.tool_calls if delta is not None else None) or []:
                c = calls.setdefault(tc.index, {"id": None, "name": "", "arguments": ""})
                if tc.id:
                    c["id"] = tc.id
                if tc.function is not None:
                    if tc.function.name:
                        c["name"] = tc.function.name
                    if tc.function.arguments:
                        c["arguments"] += tc.function.arguments
            if choice.finish_reason:
                finish = choice.finish_reason
    except Exception as e:
        if "does not support streaming" not in str(e) or text or calls:
            raise
        # Provider without streaming in aisuite: one non-streaming call instead.
        resp = await client.chat.completions.acreate(model=model, **kwargs)
        choice = resp.choices[0]
        text = choice.message.content or ""
        if text:
            emit({"type": "text", "text": text})
        finish = getattr(choice, "finish_reason", None)
        calls = {
            i: {"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
            for i, tc in enumerate(choice.message.tool_calls or [])
        }
    return to_anthropic_turn(text, [calls[i] for i in sorted(calls)], finish)


# ---- router ------------------------------------------------------------------------


class ModelRouter:
    """The agent's model function: picks the configured model by id for each call."""

    def __init__(self, store: SettingsStore, settings: Settings,
                 anthropic_client: Callable[[dict], Any] | None = None,
                 aisuite_client: Callable[[str, dict], Any] | None = None,
                 gemini_client: Callable[[dict], Any] | None = None):
        self.store = store
        self.settings = settings
        self._make_anthropic = anthropic_client or (lambda cfg: anthropic.AsyncAnthropic(**cfg))
        self._make_aisuite = aisuite_client or _make_aisuite_client
        self._make_gemini = gemini_client or _make_gemini_client
        self._clients: dict[tuple, Any] = {}

    def _client(self, provider: str, cfg: dict) -> Any:
        key = (provider, tuple(sorted(cfg.items())))  # new client when the settings change
        if key not in self._clients:
            if PROVIDERS[provider].native:
                self._clients[key] = self._make_anthropic(cfg)
            elif provider == "gemini":
                self._clients[key] = self._make_gemini(cfg)
            else:
                self._clients[key] = self._make_aisuite(provider, cfg)
        return self._clients[key]

    async def __call__(self, system: str, messages: list[dict], tools: list[dict], emit: Emit,
                       model_id: str | None = None) -> dict:
        entry = self.store.get_model(model_id)
        if entry is None:
            raise ModelError(f"The model {model_id!r} isn't configured any more. Pick another one.")
        spec = PROVIDERS[entry.provider]
        if not self.store.is_configured(entry.provider):
            raise ModelError(f"{spec.label} has no API key. Add one in Settings.")
        emit({"type": "model", "model_id": entry.id, "label": entry.label})
        cfg = self.store.provider_config(entry.provider)
        if spec.native:
            return await call_claude(self._client(entry.provider, cfg), entry, self.settings,
                                     system, messages, tools, emit)
        try:
            if entry.provider == "gemini":
                return await call_gemini(self._client("gemini", cfg), entry, system, messages, tools, emit)
            return await call_aisuite(self._client(entry.provider, cfg), entry, system, messages, tools, emit)
        except ModelError:
            raise
        except Exception as e:  # provider SDK errors differ; show a short, readable message
            detail = str(e).strip().splitlines()[0][:300] if str(e).strip() else type(e).__name__
            raise ModelError(f"{spec.label} error ({entry.model}): {detail}") from e


def _make_gemini_client(cfg: dict) -> Any:
    from google import genai

    return genai.Client(api_key=cfg["api_key"])


def _make_aisuite_client(provider: str, cfg: dict) -> Any:
    import aisuite  # imported lazily: only needed for non-Claude providers

    cfg = dict(cfg)
    if provider == "ollama":
        # A local model may first have to load into memory, then read the whole prompt
        # (system + 15 tool definitions) before its first token: far past aisuite's 30 s.
        cfg.setdefault("timeout", LOCAL_TIMEOUT)
    return aisuite.Client(provider_configs={provider: cfg})


LOCAL_TIMEOUT = 300.0  # seconds


ModelFn = Callable[..., Awaitable[dict[str, Any]]]
