"""Settings, read from environment variables (and backend/.env if present)."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

_PKG_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = _PKG_ROOT if (_PKG_ROOT / "data").is_dir() else Path.cwd()


def load_dotenv(path: Path = BACKEND_DIR / ".env") -> None:
    """Read KEY=VALUE lines; real environment variables take precedence."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _default_mcp_command() -> str:
    """The horilla-mcp executable installed next to this interpreter, else on PATH."""
    scripts = Path(sys.executable).parent
    for name in ("horilla-mcp.exe", "horilla-mcp"):
        if (scripts / name).is_file():
            return str(scripts / name)
    return shutil.which("horilla-mcp") or "horilla-mcp"


@dataclass
class Settings:
    model: str = "claude-opus-5-5"
    effort: str = "medium"
    max_tokens: int = 64000
    max_agent_steps: int = 12
    handbook_path: Path = BACKEND_DIR / "data" / "handbook.md"
    settings_path: Path = BACKEND_DIR / "data" / "settings.json"  # models + provider keys (UI Settings)
    mcp_command: str = field(default_factory=_default_mcp_command)
    horilla_url: str = "http://localhost:8000"
    admin_users: set[str] = field(default_factory=lambda: {"admin"})  # may change Settings
    session_idle_minutes: int = 480
    max_sessions: int = 10_000
    # Shared state for running several API servers: Postgres for sessions, conversations
    # and Settings. Unset: everything stays in this process (one server only).
    database_url: str | None = None
    session_secret: str | None = None  # encrypts Horilla tokens and API keys in Postgres
    # Handbook RAG: "auto" uses pgvector when DATABASE_URL and an embedding provider are set
    # (else falls back to keyword search); "pgvector" requires it; "keyword" forces TF-IDF.
    rag_mode: str = "auto"
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dimensions: int | None = None
    # horilla-mcp as a shared HTTP service (`horilla-mcp --http --delegated`). Unset: the API
    # starts one horilla-mcp over stdio, also in delegated mode.
    mcp_url: str | None = None
    mcp_token: str | None = None
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:3000"])

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        s = cls()
        s.model = os.environ.get("CLAUDE_MODEL", s.model)
        s.effort = os.environ.get("CLAUDE_EFFORT", s.effort)
        s.mcp_command = os.environ.get("HORILLA_MCP_COMMAND", s.mcp_command)
        if path := os.environ.get("HANDBOOK_PATH"):
            s.handbook_path = Path(path)
        if path := os.environ.get("SETTINGS_PATH"):
            s.settings_path = Path(path)
        s.horilla_url = os.environ.get("HORILLA_URL", s.horilla_url)
        if users := os.environ.get("ADMIN_USERS"):
            s.admin_users = {u.strip() for u in users.split(",") if u.strip()}
        s.session_idle_minutes = int(os.environ.get("SESSION_IDLE_MINUTES", s.session_idle_minutes))
        s.max_sessions = int(os.environ.get("MAX_SESSIONS", s.max_sessions))
        s.database_url = os.environ.get("DATABASE_URL") or None
        s.session_secret = os.environ.get("SESSION_SECRET") or None
        s.rag_mode = (os.environ.get("RAG_MODE") or s.rag_mode).strip().lower()
        s.embedding_provider = (os.environ.get("EMBEDDING_PROVIDER") or "").strip().lower() or None
        s.embedding_model = (os.environ.get("EMBEDDING_MODEL") or "").strip() or None
        if dims := os.environ.get("EMBEDDING_DIMENSIONS"):
            s.embedding_dimensions = int(dims)
        s.mcp_url = os.environ.get("HORILLA_MCP_URL") or None
        s.mcp_token = os.environ.get("HORILLA_MCP_TOKEN") or None
        if origins := os.environ.get("CORS_ORIGINS"):
            s.cors_origins = [o.strip() for o in origins.split(",") if o.strip()]
        return s
