"""Sign-in: users log in with their Horilla account and get a session of their own.

Login checks the username and password against Horilla's /api/auth/login/ and keeps
only the tokens Horilla returns, never the password. Each session gets its own
horilla-mcp process started with that user's tokens, and its own agent with its own
conversation memory, so every tool call runs with the signed-in user's Horilla
permissions and nobody can read or continue another user's conversations.

The browser holds an opaque random session token and sends it as
`Authorization: Bearer <token>`. Sessions live in memory: restarting the API signs
everyone out.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

log = logging.getLogger(__name__)


class AuthError(Exception):
    """Login failed; the message is safe to show the user. `status` is the HTTP status."""

    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class User:
    username: str
    name: str
    employee_id: int | None
    role: str  # Horilla's role: hrexec, manager or employee
    is_admin: bool  # may change the app's Settings (ADMIN_USERS)

    def public(self) -> dict[str, Any]:
        return {"username": self.username, "name": self.name, "employee_id": self.employee_id,
                "role": self.role, "is_admin": self.is_admin}


@dataclass
class Login:
    """What Horilla's login returns, minus anything we don't need."""

    access: str
    refresh: str | None
    employee: dict[str, Any] | None
    role: str


# login(username, password) -> Login; raises AuthError
HorillaLogin = Callable[[str, str], Awaitable[Login]]
# logout(refresh_token) -> None (best effort)
HorillaLogout = Callable[[str], Awaitable[None]]
# open_session(user, login) -> (agent, close)
OpenSession = Callable[[User, Login], Awaitable[tuple[Any, Callable[[], Awaitable[None]]]]]


class HorillaAuth:
    """Calls Horilla's auth endpoints."""

    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url + "/api/auth/", timeout=15, transport=self._transport)

    async def login(self, username: str, password: str) -> Login:
        try:
            async with self._client() as c:
                resp = await c.post("login/", json={"username": username, "password": password})
        except httpx.HTTPError:
            raise AuthError(f"Could not reach Horilla at {self.base_url}.", 503) from None
        if resp.status_code in (400, 401):
            raise AuthError("Wrong username or password.")
        if resp.status_code == 403:
            raise AuthError("Horilla has locked this account after too many failed attempts. "
                            "Try again later or ask an admin to unlock it.", 403)
        if resp.status_code == 429:
            raise AuthError("Too many sign-in attempts. Wait a minute and try again.", 429)
        if resp.status_code != 200:
            raise AuthError(f"Horilla sign-in failed ({resp.status_code}).", 502)
        data = resp.json()
        return Login(access=data["access"], refresh=data.get("refresh"), employee=data.get("employee"),
                     role=(data.get("capabilities") or {}).get("role") or "employee")

    async def logout(self, refresh: str) -> None:
        try:
            async with self._client() as c:
                await c.post("logout/", json={"refresh": refresh})
        except httpx.HTTPError:
            log.warning("Horilla logout failed; the refresh token stays valid until it expires")


@dataclass
class Session:
    token: str
    user: User
    agent: Any
    close: Callable[[], Awaitable[None]]
    refresh: str | None
    last_seen: float = field(default_factory=time.monotonic)


class SessionManager:
    def __init__(self, login: HorillaLogin, logout: HorillaLogout, open_session: OpenSession, *,
                 admin_users: set[str], idle_timeout: float = 8 * 3600, max_sessions: int = 50):
        self._login = login
        self._logout = logout
        self._open = open_session
        self.admin_users = {u.lower() for u in admin_users}
        self.idle_timeout = idle_timeout
        self.max_sessions = max_sessions
        self._sessions: dict[str, Session] = {}
        self._lock = asyncio.Lock()

    async def login(self, username: str, password: str) -> Session:
        username = username.strip()
        if not username or not password:
            raise AuthError("Enter your username and password.", 400)
        await self._expire_idle()
        if len(self._sessions) >= self.max_sessions:
            raise AuthError("Too many people are signed in right now. Try again later.", 503)
        login = await self._login(username, password)
        employee = login.employee or {}
        user = User(username=username, name=employee.get("full_name") or username,
                    employee_id=employee.get("id"), role=login.role,
                    is_admin=username.lower() in self.admin_users)
        try:
            agent, close = await self._open(user, login)
        except Exception:
            log.exception("could not start a session for %s", username)
            if login.refresh:
                await self._logout(login.refresh)
            raise AuthError("Signed in to Horilla, but the assistant could not start. "
                            "Check the API logs.", 503) from None
        session = Session(token=secrets.token_urlsafe(32), user=user, agent=agent, close=close,
                          refresh=login.refresh)
        self._sessions[session.token] = session
        return session

    def get(self, token: str | None) -> Session | None:
        session = self._sessions.get(token or "")
        if session is None:
            return None
        if time.monotonic() - session.last_seen > self.idle_timeout:
            return None  # closed by the next _expire_idle
        session.last_seen = time.monotonic()
        return session

    async def logout(self, token: str) -> None:
        session = self._sessions.pop(token, None)
        if session:
            await self._end(session)

    async def close_all(self) -> None:
        sessions, self._sessions = list(self._sessions.values()), {}
        for s in sessions:
            await self._end(s, horilla_logout=False)

    async def _expire_idle(self) -> None:
        async with self._lock:
            now = time.monotonic()
            stale = [t for t, s in self._sessions.items() if now - s.last_seen > self.idle_timeout]
            for token in stale:
                await self._end(self._sessions.pop(token))

    async def _end(self, session: Session, horilla_logout: bool = True) -> None:
        try:
            await session.close()
        except Exception:
            log.exception("closing the session for %s failed", session.user.username)
        if horilla_logout and session.refresh:
            await self._logout(session.refresh)

    def __len__(self) -> int:
        return len(self._sessions)
