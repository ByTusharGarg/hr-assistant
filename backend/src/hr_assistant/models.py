"""Model settings: which providers are set up and which models the chat can use.

Edited from the UI's Settings page and stored server-side in a JSON file
(data/settings.json by default). API keys are written to that file but never sent
back to the browser; the API only reports whether a key is set and its last four
characters. A key can also come from the provider's usual environment variable.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class ProviderSpec:
    label: str
    env_key: str | None  # environment variable the provider reads its API key from
    fields: tuple[str, ...]  # settings the UI shows: "api_key", "base_url"
    native: bool = False  # True: called with the Anthropic SDK; False: through aisuite
    efforts: bool = False  # supports the `effort` setting


PROVIDERS: dict[str, ProviderSpec] = {
    "anthropic": ProviderSpec("Anthropic (Claude)", "ANTHROPIC_API_KEY", ("api_key",), native=True, efforts=True),
    "openai": ProviderSpec("OpenAI", "OPENAI_API_KEY", ("api_key", "base_url")),
    "gemini": ProviderSpec("Google Gemini", "GEMINI_API_KEY", ("api_key",)),
    "groq": ProviderSpec("Groq", "GROQ_API_KEY", ("api_key",)),
    "mistral": ProviderSpec("Mistral", "MISTRAL_API_KEY", ("api_key",)),
    "deepseek": ProviderSpec("DeepSeek", "DEEPSEEK_API_KEY", ("api_key",)),
    "openrouter": ProviderSpec("OpenRouter", "OPENROUTER_API_KEY", ("api_key",)),
    "xai": ProviderSpec("xAI (Grok)", "XAI_API_KEY", ("api_key",)),
    "ollama": ProviderSpec("Ollama (local)", None, ("base_url",)),
}

EFFORTS = ("low", "medium", "high")
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


class SettingsError(ValueError):
    """Invalid settings sent by the UI; the message is shown to the user."""


@dataclass
class ModelEntry:
    id: str  # stable id the UI sends with each message
    label: str
    provider: str
    model: str  # the provider's model name, e.g. "claude-opus-5-5" or "gpt-5"
    effort: str | None = None


def default_settings(model: str = "claude-opus-5-5", effort: str = "medium") -> dict[str, Any]:
    models = [
        ModelEntry("claude-opus-5-5", "Claude Opus 5.5", "anthropic", "claude-opus-5-5", effort),
        ModelEntry("claude-sonnet-5-5", "Claude Sonnet 5.5", "anthropic", "claude-sonnet-5-5", effort),
    ]
    if model not in {m.model for m in models}:
        models.insert(0, ModelEntry(_slug(model), model, "anthropic", model, effort))
    return {
        "providers": {},
        "models": [asdict(m) for m in models],
        "default_model": next(m.id for m in models if m.model == model),
    }


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-")[:64] or "model"


class SettingsBackend(Protocol):
    def load_settings(self) -> dict[str, Any] | None: ...
    def save_settings(self, data: dict[str, Any]) -> None: ...


class _FileBackend:
    def __init__(self, path: Path):
        self.path = path

    def load_settings(self) -> dict[str, Any] | None:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.is_file() else None

    def save_settings(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)


class SettingsStore:
    """The models and provider credentials. `backend` is a JSON file path or a storage
    (storage.PostgresStorage when several API servers share settings); `reload()` picks up
    changes another server saved."""

    def __init__(self, backend: Path | SettingsBackend, defaults: dict[str, Any] | None = None,
                 max_age: float = 5.0):
        self.backend = _FileBackend(backend) if isinstance(backend, Path) else backend
        self.max_age = max_age
        self._lock = threading.Lock()
        self._defaults = defaults or default_settings()
        self._data = self._defaults
        self._loaded_at = 0.0
        self.reload(force=True)

    def reload(self, force: bool = False) -> None:
        """Re-read the saved settings if the copy in memory is older than `max_age` seconds."""
        if not force and time.monotonic() - self._loaded_at < self.max_age:
            return
        saved = self.backend.load_settings()
        self._data = self._validate(saved, keep_keys=None) if saved else self._defaults
        self._loaded_at = time.monotonic()

    # ---- reading -------------------------------------------------------------

    def models(self) -> list[ModelEntry]:
        return [ModelEntry(**m) for m in self._data["models"]]

    def get_model(self, model_id: str | None) -> ModelEntry | None:
        model_id = model_id or self._data["default_model"]
        return next((m for m in self.models() if m.id == model_id), None)

    @property
    def default_model(self) -> str:
        return self._data["default_model"]

    def provider_config(self, provider: str) -> dict[str, str]:
        """Credentials and options for one provider (settings first, then environment)."""
        stored = dict(self._data["providers"].get(provider, {}))
        spec = PROVIDERS[provider]
        if not stored.get("api_key") and spec.env_key and os.environ.get(spec.env_key):
            stored["api_key"] = os.environ[spec.env_key]
        return {k: v for k, v in stored.items() if v}

    def is_configured(self, provider: str) -> bool:
        spec = PROVIDERS[provider]
        cfg = self.provider_config(provider)
        return bool(cfg.get("api_key")) if "api_key" in spec.fields else True

    def public(self) -> dict[str, Any]:
        """Everything the UI needs, without secrets."""
        providers = []
        for key, spec in PROVIDERS.items():
            stored = self._data["providers"].get(key, {})
            env = bool(spec.env_key and os.environ.get(spec.env_key))
            api_key = stored.get("api_key") or ""
            providers.append({
                "key": key,
                "label": spec.label,
                "fields": list(spec.fields),
                "efforts": spec.efforts,
                "env_key": spec.env_key,
                "key_source": "settings" if api_key else ("env" if env else None),
                "key_hint": api_key[-4:] if len(api_key) >= 8 else None,
                "base_url": stored.get("base_url") or None,
                "configured": self.is_configured(key),
            })
        return {
            "providers": providers,
            "models": [
                {**asdict(m), "available": self.is_configured(m.provider)} for m in self.models()
            ],
            "default_model": self.default_model,
            "efforts": list(EFFORTS),
        }

    # ---- writing -------------------------------------------------------------

    def update(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Apply settings from the UI. For each provider, an omitted or null api_key keeps
        the stored key, an empty string removes it."""
        with self._lock:
            self.reload(force=True)  # keep keys another server saved in the meantime
            data = self._validate(payload, keep_keys=self._data["providers"])
            self.backend.save_settings(data)
            self._data = data
            self._loaded_at = time.monotonic()
        return self.public()

    @staticmethod
    def _validate(payload: dict[str, Any], keep_keys: dict[str, dict] | None) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise SettingsError("Settings must be an object.")
        providers: dict[str, dict[str, str]] = {}
        incoming = payload.get("providers") or {}
        if not isinstance(incoming, dict):
            raise SettingsError("providers must be an object.")
        for key in set(incoming) | set(keep_keys or {}):
            if key not in PROVIDERS:
                raise SettingsError(f"Unknown provider {key!r}.")
            new = incoming.get(key) or {}
            old = (keep_keys or {}).get(key, {})
            entry: dict[str, str] = {}
            for field in PROVIDERS[key].fields:
                value = new.get(field)
                if value is None:  # not sent: keep what was stored
                    value = old.get(field, "")
                if not isinstance(value, str) or len(value) > 500:
                    raise SettingsError(f"{key}.{field} must be a string.")
                value = value.strip()
                if field == "base_url" and value and not re.match(r"^https?://", value):
                    raise SettingsError(f"{PROVIDERS[key].label}: base URL must start with http:// or https://")
                if value:
                    entry[field] = value
            if entry:
                providers[key] = entry

        models_in = payload.get("models")
        if not isinstance(models_in, list) or not models_in:
            raise SettingsError("Add at least one model.")
        if len(models_in) > 50:
            raise SettingsError("At most 50 models.")
        models, seen = [], set()
        for m in models_in:
            if not isinstance(m, dict):
                raise SettingsError("Each model must be an object.")
            provider = m.get("provider")
            if provider not in PROVIDERS:
                raise SettingsError(f"Unknown provider {provider!r}.")
            name = str(m.get("model") or "").strip()
            if not name or len(name) > 200:
                raise SettingsError("Each model needs a model name.")
            label = str(m.get("label") or "").strip()[:80] or name
            model_id = str(m.get("id") or "").strip() or _slug(f"{provider}-{name}")
            if not _ID.match(model_id):
                raise SettingsError(f"Model id {model_id!r} may use only a-z, 0-9, '.', '_' and '-'.")
            if model_id in seen:
                raise SettingsError(f"Two models share the id {model_id!r}.")
            seen.add(model_id)
            effort = m.get("effort") or None
            if effort is not None and (not PROVIDERS[provider].efforts or effort not in EFFORTS):
                effort = None
            models.append(asdict(ModelEntry(model_id, label, provider, name, effort)))

        default = payload.get("default_model") or models[0]["id"]
        if default not in seen:
            raise SettingsError("The default model must be one of the models.")
        return {"providers": providers, "models": models, "default_model": default}
