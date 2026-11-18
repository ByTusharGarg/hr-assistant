"""Settings, read from environment variables (and backend/.env if present)."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]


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
    max_sessions: int = 50  # one horilla-mcp process each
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
        if origins := os.environ.get("CORS_ORIGINS"):
            s.cors_origins = [o.strip() for o in origins.split(",") if o.strip()]
        return s
