"""Where the API keeps its state: sign-in sessions, who owns which conversation, the
LangGraph checkpoints (conversation history and pending approvals) and the Settings.

MemoryStorage keeps everything in this process: fine for one server and for tests.
PostgresStorage keeps it in Postgres, so any number of API servers can sit behind a
load balancer without sticky sessions: a session made on one server works on all of
them, and an action proposed on one can be approved on another.

Secrets at rest (users' Horilla tokens, provider API keys) are encrypted with a key
derived from SESSION_SECRET.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from cryptography.fernet import Fernet, InvalidToken


@dataclass(frozen=True)
class Tokens:
    """A user's Horilla tokens, kept server-side only."""

    access: str
    refresh: str | None
    employee: dict[str, Any] | None = None


@dataclass
class SessionRecord:
    token_hash: str  # sha256 of the browser's session token; the token itself is never stored
    user: dict[str, Any]  # auth.User.public()
    tokens: Tokens
    created: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def fernet_from_secret(secret: str) -> Fernet:
    if len(secret) < 32:
        raise ValueError("SESSION_SECRET must be at least 32 characters.")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


# refresh(current) -> new tokens; raises if the session can't be renewed
Refresher = Callable[[Tokens], Awaitable[Tokens]]


class Storage(Protocol):
    checkpointer: Any

    async def setup(self) -> None: ...
    async def close(self) -> None: ...

    async def save_session(self, record: SessionRecord) -> None: ...
    async def get_session(self, token_hash: str) -> SessionRecord | None: ...
    async def touch_session(self, token_hash: str, now: float) -> None: ...
    async def delete_session(self, token_hash: str) -> SessionRecord | None: ...
    async def pop_idle_sessions(self, last_seen_before: float) -> list[SessionRecord]: ...
    async def count_sessions(self) -> int: ...
    async def fresh_tokens(self, token_hash: str, stale: Callable[[Tokens], bool],
                           refresh: Refresher) -> Tokens | None: ...

    async def claim_thread(self, thread_id: str, username: str) -> bool: ...
    async def thread_owner(self, thread_id: str) -> str | None: ...

    def load_settings(self) -> dict[str, Any] | None: ...
    def save_settings(self, data: dict[str, Any]) -> None: ...


# ---- in memory ----------------------------------------------------------------------


class MemoryStorage:
    """Everything in this process. Settings go to a JSON file when `settings_path` is given."""

    def __init__(self, settings_path=None):
        from langgraph.checkpoint.memory import InMemorySaver

        self.checkpointer = InMemorySaver()
        self.settings_path = settings_path
        self._sessions: dict[str, SessionRecord] = {}
        self._threads: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def setup(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def save_session(self, record: SessionRecord) -> None:
        self._sessions[record.token_hash] = record

    async def get_session(self, token_hash: str) -> SessionRecord | None:
        return self._sessions.get(token_hash)

    async def touch_session(self, token_hash: str, now: float) -> None:
        if record := self._sessions.get(token_hash):
            record.last_seen = now

    async def delete_session(self, token_hash: str) -> SessionRecord | None:
        self._locks.pop(token_hash, None)
        return self._sessions.pop(token_hash, None)

    async def pop_idle_sessions(self, last_seen_before: float) -> list[SessionRecord]:
        stale = [h for h, r in self._sessions.items() if r.last_seen < last_seen_before]
        return [r for h in stale if (r := await self.delete_session(h))]

    async def count_sessions(self) -> int:
        return len(self._sessions)

    async def fresh_tokens(self, token_hash, stale, refresh):
        lock = self._locks.setdefault(token_hash, asyncio.Lock())
        async with lock:
            record = self._sessions.get(token_hash)
            if record is None:
                return None
            if stale(record.tokens):
                record.tokens = await refresh(record.tokens)
            return record.tokens

    async def claim_thread(self, thread_id: str, username: str) -> bool:
        owner = self._threads.setdefault(thread_id, username)
        return owner == username

    async def thread_owner(self, thread_id: str) -> str | None:
        return self._threads.get(thread_id)

    def load_settings(self) -> dict[str, Any] | None:
        if self.settings_path and self.settings_path.is_file():
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        return None

    def save_settings(self, data: dict[str, Any]) -> None:
        if not self.settings_path:
            return
        self.settings_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.settings_path)


# ---- Postgres -----------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS hr_sessions (
    token_hash text PRIMARY KEY,
    username   text NOT NULL,
    user_json  jsonb NOT NULL,
    tokens     bytea NOT NULL,           -- Fernet-encrypted Horilla tokens
    created_at double precision NOT NULL,
    last_seen  double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS hr_sessions_last_seen ON hr_sessions (last_seen);
CREATE TABLE IF NOT EXISTS hr_threads (
    thread_id  text PRIMARY KEY,
    username   text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS hr_threads_username ON hr_threads (username);
CREATE TABLE IF NOT EXISTS hr_settings (
    id         int PRIMARY KEY CHECK (id = 1),
    data       bytea NOT NULL,           -- Fernet-encrypted JSON (holds provider API keys)
    updated_at timestamptz NOT NULL DEFAULT now()
);
"""


class PostgresStorage:
    def __init__(self, dsn: str, secret: str, *, max_pool: int = 10):
        from psycopg.rows import dict_row
        from psycopg_pool import AsyncConnectionPool

        self.dsn = dsn
        self._fernet = fernet_from_secret(secret)
        # The checkpointer needs autocommit and no server-side prepared statements.
        self.pool = AsyncConnectionPool(
            dsn, min_size=1, max_size=max_pool, open=False,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        self.checkpointer = None

    async def setup(self) -> None:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        await self.pool.open(wait=True, timeout=15)
        async with self.pool.connection() as conn:
            for statement in filter(str.strip, SCHEMA.split(";")):
                await conn.execute(statement)
        self.checkpointer = AsyncPostgresSaver(self.pool)
        await self.checkpointer.setup()

    async def close(self) -> None:
        await self.pool.close()

    # -- encryption --

    def _seal(self, obj: Any) -> bytes:
        return self._fernet.encrypt(json.dumps(obj).encode())

    def _open(self, blob: bytes) -> Any:
        return json.loads(self._fernet.decrypt(bytes(blob)))

    def _record(self, row: dict) -> SessionRecord | None:
        try:
            tokens = Tokens(**self._open(row["tokens"]))
        except (InvalidToken, TypeError, ValueError):
            return None  # SESSION_SECRET changed: treat as signed out
        return SessionRecord(token_hash=row["token_hash"], user=row["user_json"], tokens=tokens,
                             created=row["created_at"], last_seen=row["last_seen"])

    # -- sessions --

    async def save_session(self, r: SessionRecord) -> None:
        from psycopg.types.json import Jsonb

        async with self.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO hr_sessions (token_hash, username, user_json, tokens, created_at, last_seen) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (token_hash) DO UPDATE SET "
                "user_json = EXCLUDED.user_json, tokens = EXCLUDED.tokens, last_seen = EXCLUDED.last_seen",
                (r.token_hash, r.user["username"], Jsonb(r.user), self._seal(asdict(r.tokens)),
                 r.created, r.last_seen))

    async def get_session(self, token_hash: str) -> SessionRecord | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT * FROM hr_sessions WHERE token_hash = %s", (token_hash,))
            row = await cur.fetchone()
        return self._record(row) if row else None

    async def touch_session(self, token_hash: str, now: float) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE hr_sessions SET last_seen = %s WHERE token_hash = %s",
                               (now, token_hash))

    async def delete_session(self, token_hash: str) -> SessionRecord | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute("DELETE FROM hr_sessions WHERE token_hash = %s RETURNING *",
                                     (token_hash,))
            row = await cur.fetchone()
        return self._record(row) if row else None

    async def pop_idle_sessions(self, last_seen_before: float) -> list[SessionRecord]:
        async with self.pool.connection() as conn:
            cur = await conn.execute("DELETE FROM hr_sessions WHERE last_seen < %s RETURNING *",
                                     (last_seen_before,))
            rows = await cur.fetchall()
        return [r for row in rows if (r := self._record(row))]

    async def count_sessions(self) -> int:
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT count(*) AS n FROM hr_sessions")
            return (await cur.fetchone())["n"]

    async def fresh_tokens(self, token_hash, stale, refresh):
        # The row lock makes refreshes take turns across every API server: Horilla rotates
        # refresh tokens and blacklists the old one, so two concurrent refreshes would
        # sign the user out.
        async with self.pool.connection() as conn:
            async with conn.transaction():
                cur = await conn.execute(
                    "SELECT * FROM hr_sessions WHERE token_hash = %s FOR UPDATE", (token_hash,))
                row = await cur.fetchone()
                record = self._record(row) if row else None
                if record is None:
                    return None
                if not stale(record.tokens):
                    return record.tokens
                tokens = await refresh(record.tokens)
                await conn.execute("UPDATE hr_sessions SET tokens = %s WHERE token_hash = %s",
                                   (self._seal(asdict(tokens)), token_hash))
                return tokens

    # -- conversations --

    async def claim_thread(self, thread_id: str, username: str) -> bool:
        async with self.pool.connection() as conn:
            await conn.execute("INSERT INTO hr_threads (thread_id, username) VALUES (%s, %s) "
                               "ON CONFLICT (thread_id) DO NOTHING", (thread_id, username))
        return await self.thread_owner(thread_id) == username

    async def thread_owner(self, thread_id: str) -> str | None:
        async with self.pool.connection() as conn:
            cur = await conn.execute("SELECT username FROM hr_threads WHERE thread_id = %s", (thread_id,))
            row = await cur.fetchone()
        return row["username"] if row else None

    # -- settings (sync: SettingsStore is sync and reads are rare and tiny) --

    def load_settings(self) -> dict[str, Any] | None:
        import psycopg

        with psycopg.connect(self.dsn) as conn:
            row = conn.execute("SELECT data FROM hr_settings WHERE id = 1").fetchone()
        if not row:
            return None
        try:
            return self._open(row[0])
        except InvalidToken:
            return None

    def save_settings(self, data: dict[str, Any]) -> None:
        import psycopg

        with psycopg.connect(self.dsn) as conn:
            conn.execute("INSERT INTO hr_settings (id, data, updated_at) VALUES (1, %s, now()) "
                         "ON CONFLICT (id) DO UPDATE SET data = EXCLUDED.data, updated_at = now()",
                         (self._seal(data),))


