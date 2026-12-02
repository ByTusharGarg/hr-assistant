"""Sign-in: users log in with their Horilla account; the assistant then acts as them.

Login checks the username and password against Horilla's /api/auth/login/ and keeps
only the tokens Horilla returns, never the password. The tokens stay on the server
(encrypted at rest in Postgres) and go with every tool call to horilla-mcp, so each
call runs with the signed-in user's Horilla permissions. The browser holds an opaque
random session token, sent as `Authorization: Bearer <token>`; only its hash is stored.

Sessions live in a Storage (see storage.py), so with Postgres any API server can serve
any signed-in user.
"""

from __future__ import annotations

import base64
import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .storage import SessionRecord, Storage, Tokens, hash_token

log = logging.getLogger(__name__)

REFRESH_MARGIN = 300  # renew the Horilla access token when it has less than this many seconds left
TOUCH_EVERY = 60  # write last_seen at most once a minute per session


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


@dataclass(frozen=True)
class Session:
    token_hash: str
    user: User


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

    async def refresh(self, refresh_token: str) -> tuple[str, str | None]:
        """New (access, refresh) tokens; Horilla rotates the refresh token on every use."""
        try:
            async with self._client() as c:
                resp = await c.post("refresh/", json={"refresh": refresh_token})
        except httpx.HTTPError:
            raise AuthError(f"Could not reach Horilla at {self.base_url}.", 503) from None
        if resp.status_code in (400, 401, 403):
            raise AuthError("Your Horilla session has ended. Sign in again.", 401)
        if resp.status_code == 429:
            raise AuthError("Too many session refresh attempts. Try again in a moment.", 429)
        if resp.status_code != 200:
            raise AuthError(f"Horilla session refresh failed ({resp.status_code}).", 502)
        data = resp.json()
        return data["access"], data.get("refresh", refresh_token)

    async def logout(self, refresh_token: str) -> None:
        try:
            async with self._client() as c:
                await c.post("logout/", json={"refresh": refresh_token})
        except httpx.HTTPError:
            log.warning("Horilla logout failed; the refresh token stays valid until it expires")


def token_expiry(jwt: str) -> float | None:
    """The `exp` claim of a JWT, read without verifying it (Horilla verifies; this only
    decides when to renew)."""
    try:
        payload = jwt.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except (IndexError, ValueError, KeyError, TypeError):
        return None


class SessionManager:
    def __init__(self, storage: Storage, horilla: HorillaAuth | Any, *, admin_users: set[str],
                 idle_timeout: float = 8 * 3600, max_sessions: int = 10_000):
        self.storage = storage
        self.horilla = horilla
        self.admin_users = {u.lower() for u in admin_users}
        self.idle_timeout = idle_timeout
        self.max_sessions = max_sessions

    async def login(self, username: str, password: str) -> tuple[str, User]:
        """Returns the browser's session token and the user."""
        username = username.strip()
        if not username or not password:
            raise AuthError("Enter your username and password.", 400)
        await self.expire_idle()
        if await self.storage.count_sessions() >= self.max_sessions:
            raise AuthError("Too many people are signed in right now. Try again later.", 503)
        login = await self.horilla.login(username, password)
        employee = login.employee or {}
        user = User(username=username, name=employee.get("full_name") or username,
                    employee_id=employee.get("id"), role=login.role,
                    is_admin=username.lower() in self.admin_users)
        token = secrets.token_urlsafe(32)
        await self.storage.save_session(SessionRecord(
            token_hash=hash_token(token), user=user.public(),
            tokens=Tokens(login.access, login.refresh, login.employee)))
        return token, user

    async def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        token_hash = hash_token(token)
        record = await self.storage.get_session(token_hash)
        if record is None:
            return None
        now = time.time()
        if now - record.last_seen > self.idle_timeout:
            await self._end(record)
            await self.storage.delete_session(token_hash)
            return None
        if now - record.last_seen > TOUCH_EVERY:
            await self.storage.touch_session(token_hash, now)
        return Session(token_hash=token_hash, user=User(**record.user))

    async def horilla_user(self, session: Session, *, stale_token: str | None = None) -> dict[str, Any] | None:
        """The user's Horilla credentials for tool calls, renewing the access token first if
        it's about to expire (or matches `stale_token`). None if the session has ended."""

        def stale(t: Tokens) -> bool:
            if stale_token is not None and t.access == stale_token:
                return True
            exp = token_expiry(t.access)
            return exp is not None and exp - time.time() < REFRESH_MARGIN

        async def refresh(t: Tokens) -> Tokens:
            if not t.refresh:
                raise AuthError("Your Horilla session has ended. Sign in again.")
            access, new_refresh = await self.horilla.refresh(t.refresh)
            return Tokens(access, new_refresh, t.employee)

        try:
            tokens = await self.storage.fresh_tokens(session.token_hash, stale, refresh)
        except AuthError as e:
            # Only permanent token/credential rejection ends the local session;
            # transient Horilla outages or rate limits preserve it.
            if e.status in (400, 401):
                await self.storage.delete_session(session.token_hash)
                return None
            raise
        if tokens is None:
            return None
        return {"token": tokens.access, "employee": tokens.employee}

    async def logout(self, token: str) -> None:
        record = await self.storage.delete_session(hash_token(token))
        if record:
            await self._end(record)

    async def expire_idle(self) -> None:
        for record in await self.storage.pop_idle_sessions(time.time() - self.idle_timeout):
            await self._end(record)

    async def _end(self, record: SessionRecord) -> None:
        if record.tokens.refresh:
            await self.horilla.logout(record.tokens.refresh)
