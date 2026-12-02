"""Live model discovery from configured LLM providers.

Instead of guessing model IDs, queries each configured provider's `/models` (or Ollama
`/api/tags`) endpoint using the saved API key / base URL and updates SettingsStore with
the chat-capable models actually available to that account.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from typing import Any

import httpx

from .models import PROVIDERS, ModelEntry, SettingsStore, _slug, default_settings

log = logging.getLogger(__name__)

_OPENAI_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "deepseek": "https://api.deepseek.com",
    "openrouter": "https://openrouter.ai/api/v1",
    "xai": "https://api.x.ai/v1",
}

_EXCLUDED_RE = re.compile(
    r"(embed|embedding|whisper|tts|audio|speech|transcrib|dall-e|image|imagen|"
    r"veo|sora|lyria|nano-banana|moderation|guard|rerank|ocr|aqa|robotics|"
    r"computer-use|deep-research|babbage|davinci|realtime|search-preview|learnlm)",
    re.IGNORECASE,
)

_MAX_MODELS_PER_PROVIDER = 30

Fetcher = Callable[[str, dict[str, str]], Awaitable[list[ModelEntry]]]


def _entry(provider: str, model_id: str, label: str | None = None) -> ModelEntry:
    spec = PROVIDERS[provider]
    return ModelEntry(
        id=_slug(f"{provider}-{model_id}"),
        label=(label or model_id).strip()[:80] or model_id,
        provider=provider,
        model=model_id,
        effort="medium" if spec.efforts else None,
    )


def _is_chat_model(model_id: str) -> bool:
    return not _EXCLUDED_RE.search(model_id)


def _dedupe(entries: list[ModelEntry]) -> list[ModelEntry]:
    out: list[ModelEntry] = []
    seen_ids: set[str] = set()
    seen_models: set[str] = set()
    for e in entries:
        if e.model in seen_models:
            continue
        seen_models.add(e.model)
        cid = e.id
        n = 2
        while cid in seen_ids:
            cid = f"{e.id[:58]}-{n}"
            n += 1
        seen_ids.add(cid)
        out.append(ModelEntry(cid, e.label, e.provider, e.model, e.effort))
    return out[:_MAX_MODELS_PER_PROVIDER]


async def fetch_provider_models(
    provider: str,
    cfg: dict[str, str],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[ModelEntry]:
    """Query one provider's API for available chat models."""
    if provider not in PROVIDERS:
        return []
    api_key = cfg.get("api_key", "")
    async with httpx.AsyncClient(timeout=8, transport=transport) as client:
        if provider == "anthropic":
            resp = await client.get(
                "https://api.anthropic.com/v1/models",
                headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            )
            resp.raise_for_status()
            items = resp.json().get("data") or []
            return _dedupe([
                _entry("anthropic", item["id"], item.get("display_name") or item["id"])
                for item in items if item.get("id") and _is_chat_model(item["id"])
            ])

        if provider == "gemini":
            resp = await client.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"x-goog-api-key": api_key},
                params={"pageSize": 200},
            )
            resp.raise_for_status()
            items = resp.json().get("models") or []
            entries = []
            for item in items:
                methods = item.get("supportedGenerationMethods") or []
                if "generateContent" not in methods:
                    continue
                raw_name = item.get("name") or ""
                model_id = raw_name.removeprefix("models/")
                if not model_id or not _is_chat_model(model_id):
                    continue
                # Skip dated/numeric legacy snapshots when cleaner aliases exist? Keep clean aliases first.
                entries.append(_entry("gemini", model_id, item.get("displayName") or model_id))
            # Prefer newer flash/pro models at the top of the picker.
            entries.sort(key=lambda e: ("flash" not in e.model, "pro" not in e.model, e.model), reverse=False)
            # Put newer versions (e.g. 3.x before 2.x before 1.x) first while keeping flash near top.
            entries.sort(key=lambda e: _gemini_rank(e.model))
            entries = _dedupe(entries)
            return await _drop_restricted_gemini(client, api_key, entries)

        if provider == "ollama":
            base_url = (cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
            resp = await client.get(f"{base_url}/api/tags")
            resp.raise_for_status()
            items = resp.json().get("models") or []
            return _dedupe([
                _entry("ollama", item["name"], item["name"])
                for item in items if item.get("name") and _is_chat_model(item["name"])
            ])

        base_url = (cfg.get("base_url") or _OPENAI_BASE_URLS[provider]).rstrip("/")
        resp = await client.get(
            f"{base_url}/models",
            headers={"Authorization": f"Bearer {api_key}"},
        )
        resp.raise_for_status()
        items = resp.json().get("data") or []
        entries = [
            _entry(provider, item["id"], item.get("name") or item["id"])
            for item in items if item.get("id") and _is_chat_model(item["id"])
        ]
        if provider == "openai":
            entries.sort(key=lambda e: (not e.model.startswith(("gpt-5", "gpt-4", "o3", "o4")), e.model))
        return _dedupe(entries)


async def _drop_restricted_gemini(
    client: httpx.AsyncClient, api_key: str, entries: list[ModelEntry], probe_count: int = 10
) -> list[ModelEntry]:
    """Probe the top candidates so deprecated (403/404) models are dropped and working (200)
    models sort ahead of quota-exhausted/busy (429/503) ones when picking the default."""
    head = entries[:probe_count]
    if not head:
        return entries

    async def status_of(entry: ModelEntry) -> int:
        try:
            resp = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{entry.model}:generateContent",
                headers={"x-goog-api-key": api_key},
                json={
                    "contents": [{"parts": [{"text": "hi"}]}],
                    "generationConfig": {"maxOutputTokens": 1},
                },
            )
            return resp.status_code
        except Exception:
            return 200

    statuses = await asyncio.gather(*(status_of(e) for e in head))
    working = [e for e, st in zip(head, statuses) if st == 200]
    other = [e for e, st in zip(head, statuses) if st not in (200, 403, 404)]
    return (working + other + entries[probe_count:]) or entries


def _gemini_rank(model_id: str) -> tuple:
    m = re.search(r"gemini-(\d+(?:\.\d+)?)", model_id)
    ver = -float(m.group(1)) if m else 0.0
    is_non_flash = 0 if "flash" in model_id else (1 if "pro" in model_id else 2)
    is_exp = 1 if ("exp" in model_id or "preview" in model_id or "latest" in model_id) else 0
    return (is_exp, is_non_flash, ver, model_id)


def _pick_default(models: list[dict[str, Any]], current_default: str, store: SettingsStore) -> str:
    by_id = {m["id"]: m for m in models}
    if current_default in by_id and store.is_configured(by_id[current_default]["provider"]):
        return current_default
    for m in models:
        if store.is_configured(m["provider"]):
            return m["id"]
    return current_default if current_default in by_id else models[0]["id"]


def _error_summary(err: BaseException) -> str:
    if isinstance(err, httpx.HTTPStatusError):
        return f"HTTP {err.response.status_code}"
    return type(err).__name__


async def sync_available_models(
    store: SettingsStore,
    *,
    providers: set[str] | None = None,
    removed_providers: set[str] | None = None,
    fetcher: Fetcher = fetch_provider_models,
) -> tuple[dict[str, Any], list[str]]:
    """Fetch live models for configured providers and update `store`.

    Returns `(store.public(), warnings)`. Providers whose fetch fails keep their existing
    models and emit a short warning so Settings remains usable.
    """
    if providers is None:
        targets = [
            key for key in PROVIDERS
            if (key == "ollama" and bool(store.provider_config("ollama").get("base_url")))
            or (key != "ollama" and store.is_configured(key))
        ]
    else:
        targets = [key for key in providers if key in PROVIDERS and store.is_configured(key)]

    warnings: list[str] = []
    discovered: dict[str, list[ModelEntry]] = {}
    if targets:
        results = await asyncio.gather(
            *(fetcher(key, store.provider_config(key)) for key in targets),
            return_exceptions=True,
        )
        for key, res in zip(targets, results):
            if isinstance(res, BaseException):
                log.warning("Model discovery failed for %s: %s", key, res)
                warnings.append(f"{PROVIDERS[key].label}: could not fetch models ({_error_summary(res)}).")
            elif res:
                discovered[key] = res
            else:
                warnings.append(f"{PROVIDERS[key].label}: no chat models returned.")

    existing_models = [asdict(m) for m in store.models()]
    drop_providers = set(discovered) | set(removed_providers or ())

    has_configured = bool(discovered) or any(
        store.is_configured(m["provider"]) and m["provider"] != "ollama" for m in existing_models
    )
    kept: list[dict[str, Any]] = []
    for m in existing_models:
        if m["provider"] in drop_providers:
            continue
        if has_configured and m["provider"] != "ollama" and not store.is_configured(m["provider"]):
            continue
        kept.append(m)

    used_ids = {m["id"] for m in kept}
    new_rows: list[dict[str, Any]] = []
    for key in PROVIDERS:
        for entry in discovered.get(key, []):
            cid = entry.id
            n = 2
            while cid in used_ids:
                cid = f"{entry.id[:58]}-{n}"
                n += 1
            used_ids.add(cid)
            new_rows.append(asdict(ModelEntry(cid, entry.label, entry.provider, entry.model, entry.effort)))

    merged = kept + new_rows
    if not merged:
        if not removed_providers:
            return store.public(), warnings
        merged = default_settings()["models"]

    default_id = _pick_default(merged, store.default_model, store)
    updated = await asyncio.to_thread(
        store.update,
        {"providers": {}, "models": merged, "default_model": default_id},
    )
    return updated, warnings
