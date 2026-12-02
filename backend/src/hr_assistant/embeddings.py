"""Embedding providers for pgvector handbook RAG.

Uses the API keys and base URLs already managed in SettingsStore (or env vars):
OpenAI, Google Gemini, Ollama (local), Mistral, and OpenRouter. Anthropic does not
offer an embeddings API, so when Claude is used for chat, embeddings come from one
of these providers.
"""

from __future__ import annotations

import math
from typing import Any, Protocol

import httpx

from .config import Settings
from .models import SettingsStore

DEFAULT_EMBEDDING_MODELS: dict[str, str] = {
    "openai": "text-embedding-3-small",
    "gemini": "gemini-embedding-001",
    "ollama": "nomic-embed-text",
    "mistral": "mistral-embed",
    "openrouter": "openai/text-embedding-3-small",
}

_OPENAI_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "mistral": "https://api.mistral.ai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}

_AUTO_ORDER = ("openai", "gemini", "mistral", "openrouter")
_BATCH_SIZE = 100


class EmbeddingError(RuntimeError):
    """Raised when generating embeddings fails."""


class Embedder(Protocol):
    model_id: str  # stored with each chunk in Postgres so model switches re-embed cleanly

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


def _validate_vectors(raw: list[Any], expected: int) -> list[list[float]]:
    if len(raw) != expected:
        raise EmbeddingError(f"Expected {expected} embeddings, got {len(raw)}.")
    vectors: list[list[float]] = []
    for vec in raw:
        if not isinstance(vec, list) or not vec:
            raise EmbeddingError("Embedding provider returned an empty vector.")
        floats = [float(x) for x in vec]
        if not all(math.isfinite(x) for x in floats):
            raise EmbeddingError("Embedding provider returned a non-finite value.")
        vectors.append(floats)
    return vectors


def _batched(texts: list[str], size: int = _BATCH_SIZE) -> list[list[str]]:
    return [texts[i : i + size] for i in range(0, len(texts), size)]


class OpenAIEmbedder:
    """OpenAI-compatible `/embeddings` client (OpenAI, Mistral, OpenRouter, or custom base URL)."""

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_EMBEDDING_MODELS["openai"],
        *,
        provider: str = "openai",
        base_url: str | None = None,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.model_id = f"{provider}:{model}"
        self.base_url = (base_url or _OPENAI_BASE_URLS.get(provider, _OPENAI_BASE_URLS["openai"])).rstrip("/")
        self.dimensions = dimensions
        self._transport = transport

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=30, transport=self._transport) as client:
            for batch in _batched(texts):
                payload: dict[str, Any] = {"model": self.model, "input": batch}
                if self.dimensions is not None:
                    payload["dimensions"] = self.dimensions
                try:
                    resp = await client.post(
                        f"{self.base_url}/embeddings",
                        headers={"Authorization": f"Bearer {self.api_key}"},
                        json=payload,
                    )
                except httpx.HTTPError as e:
                    raise EmbeddingError(f"Could not reach embedding API: {e}") from e
                if resp.status_code != 200:
                    raise EmbeddingError(f"Embedding API returned {resp.status_code}: {resp.text[:200]}")
                data = resp.json().get("data") or []
                data = sorted(data, key=lambda item: item.get("index", 0))
                out.extend(_validate_vectors([item.get("embedding") for item in data], len(batch)))
        return out


class GeminiEmbedder:
    """Google Gemini `batchEmbedContents` client."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_EMBEDDING_MODELS["gemini"],
        *,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.model_id = f"gemini:{model}"
        self.dimensions = dimensions
        self._transport = transport

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=30, transport=self._transport) as client:
            for batch in _batched(texts):
                requests = []
                for text in batch:
                    req: dict[str, Any] = {
                        "model": f"models/{self.model}",
                        "content": {"parts": [{"text": text}]},
                    }
                    if self.dimensions is not None:
                        req["outputDimensionality"] = self.dimensions
                    requests.append(req)
                try:
                    resp = await client.post(
                        f"{self.BASE_URL}/models/{self.model}:batchEmbedContents",
                        headers={"x-goog-api-key": self.api_key},
                        json={"requests": requests},
                    )
                except httpx.HTTPError as e:
                    raise EmbeddingError(f"Could not reach Gemini embeddings API: {e}") from e
                if resp.status_code != 200:
                    raise EmbeddingError(f"Gemini embeddings returned {resp.status_code}: {resp.text[:200]}")
                items = resp.json().get("embeddings") or []
                out.extend(_validate_vectors([item.get("values") for item in items], len(batch)))
        return out


class OllamaEmbedder:
    """Local Ollama `/api/embed` client."""

    def __init__(
        self,
        model: str = DEFAULT_EMBEDDING_MODELS["ollama"],
        *,
        base_url: str | None = None,
        dimensions: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.model = model
        self.model_id = f"ollama:{model}"
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.dimensions = dimensions
        self._transport = transport

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=120, transport=self._transport) as client:
            for batch in _batched(texts):
                payload: dict[str, Any] = {"model": self.model, "input": batch}
                if self.dimensions is not None:
                    payload["dimensions"] = self.dimensions
                try:
                    resp = await client.post(f"{self.base_url}/api/embed", json=payload)
                except httpx.HTTPError as e:
                    raise EmbeddingError(f"Could not reach Ollama at {self.base_url}: {e}") from e
                if resp.status_code != 200:
                    raise EmbeddingError(f"Ollama embeddings returned {resp.status_code}: {resp.text[:200]}")
                out.extend(_validate_vectors(resp.json().get("embeddings") or [], len(batch)))
        return out


def make_embedder(
    provider: str,
    cfg: dict[str, str],
    model: str | None = None,
    dimensions: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Embedder:
    if provider not in DEFAULT_EMBEDDING_MODELS:
        supported = ", ".join(sorted(DEFAULT_EMBEDDING_MODELS))
        raise EmbeddingError(f"Embedding provider {provider!r} is not supported (use: {supported}).")
    chosen_model = model or DEFAULT_EMBEDDING_MODELS[provider]
    if provider == "ollama":
        return OllamaEmbedder(
            chosen_model,
            base_url=cfg.get("base_url"),
            dimensions=dimensions,
            transport=transport,
        )
    api_key = cfg.get("api_key", "")
    if not api_key:
        raise EmbeddingError(f"Embedding provider {provider!r} has no API key configured.")
    if provider == "gemini":
        return GeminiEmbedder(api_key, chosen_model, dimensions=dimensions, transport=transport)
    return OpenAIEmbedder(
        api_key,
        chosen_model,
        provider=provider,
        base_url=cfg.get("base_url"),
        dimensions=dimensions,
        transport=transport,
    )


def resolve_embedder(store: SettingsStore, settings: Settings) -> Embedder | None:
    """Pick the configured embedding client from Settings/env, or None if unavailable."""
    provider = settings.embedding_provider
    if provider:
        if provider not in DEFAULT_EMBEDDING_MODELS:
            raise EmbeddingError(f"Unsupported EMBEDDING_PROVIDER {provider!r}.")
        cfg = store.provider_config(provider)
        if provider != "ollama" and not cfg.get("api_key"):
            return None
        return make_embedder(provider, cfg, model=settings.embedding_model, dimensions=settings.embedding_dimensions)

    for candidate in _AUTO_ORDER:
        if store.is_configured(candidate):
            return make_embedder(
                candidate,
                store.provider_config(candidate),
                model=settings.embedding_model,
                dimensions=settings.embedding_dimensions,
            )

    ollama_cfg = store.provider_config("ollama")
    if ollama_cfg.get("base_url") or any(m.provider == "ollama" for m in store.models()):
        return make_embedder(
            "ollama",
            ollama_cfg,
            model=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
        )
    return None
