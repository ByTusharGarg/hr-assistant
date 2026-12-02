"""HTTP API: sign in, then chat with the agent over Server-Sent Events.

POST /api/auth/login                {"username", "password"} -> {"token", "user"}
GET  /api/auth/me                   the signed-in user
POST /api/auth/logout
POST /api/chat                      {"message": "...", "thread_id"?, "model_id"?}
POST /api/chat/{thread_id}/confirm  {"approved": true|false}
GET  /api/conversations             the signed-in user's conversations, newest first
GET  /api/conversations/{id}        one conversation's turns and any pending approval
DELETE /api/conversations/{id}
GET  /api/handbook/{section_id}      a cited handbook section: {"id", "section", "text"}
GET  /api/settings                  providers (without secrets) and models
PUT  /api/settings                  save providers, keys and models (admins only)
GET  /api/health                    (no sign-in needed)

Everything except login and health needs `Authorization: Bearer <token>`.
Both chat endpoints stream `data: <json>` events: thread, model (which model is
answering), text, tool_start, tool_end, tool_skipped, confirm (an action awaits
approval), retry, error, done.

The server holds no state of its own when DATABASE_URL is set: sessions, conversations
(LangGraph checkpoints, including pending approvals) and Settings are in Postgres, and
horilla-mcp runs in delegated mode, taking the user's Horilla token with each call. So
any number of copies can run behind a load balancer, without sticky sessions.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import logging
import os
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from mcp import Client, StdioServerParameters
from pydantic import BaseModel, Field

from .agent import Agent, ModelFn
from .auth import AuthError, HorillaAuth, Session, SessionManager
from .config import Settings
from .embeddings import resolve_embedder
from .handbook import KeywordRetriever, PgVectorRetriever, Retriever
from .llm import ModelRouter
from .mcp_thread import ThreadedClient, needs_own_loop
from .model_discovery import Fetcher, fetch_provider_models, sync_available_models
from .models import PROVIDERS, SettingsError, SettingsStore, default_settings
from .storage import MemoryStorage, PostgresStorage, Storage, thread_title
from .tools import ToolBox

log = logging.getLogger(__name__)


class LoginRequest(BaseModel):
    username: str = Field(max_length=150)
    password: str = Field(max_length=256)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    model_id: str | None = Field(default=None, max_length=64)


class ConfirmRequest(BaseModel):
    approved: bool


def _sse(events: AsyncIterator[dict]) -> StreamingResponse:
    async def body():
        async for event in events:
            yield f"data: {json.dumps(event)}\n\n"
    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def make_storage(settings: Settings) -> Storage:
    if settings.database_url:
        if not settings.session_secret:
            raise SystemExit("DATABASE_URL needs SESSION_SECRET (32+ random characters) to encrypt "
                             "Horilla tokens and API keys at rest.")
        return PostgresStorage(settings.database_url, settings.session_secret)
    return MemoryStorage(settings.settings_path)


def make_retriever(settings: Settings, storage: Storage, store: SettingsStore) -> Retriever:
    mode = settings.rag_mode
    if mode not in ("auto", "pgvector", "keyword"):
        raise SystemExit(f"Invalid RAG_MODE {mode!r}; expected 'auto', 'pgvector', or 'keyword'.")
    if mode == "keyword":
        return KeywordRetriever.from_file(settings.handbook_path)
    if isinstance(storage, PostgresStorage):
        return PgVectorRetriever.from_file(
            storage.pool,
            settings.handbook_path,
            lambda: resolve_embedder(store, settings),
            strict=(mode == "pgvector"),
        )
    if mode == "pgvector":
        raise SystemExit("RAG_MODE=pgvector requires DATABASE_URL to be set.")
    return KeywordRetriever.from_file(settings.handbook_path)


def mcp_transport(settings: Settings):
    """horilla-mcp over HTTP when HORILLA_MCP_URL is set, else one stdio process; both in
    delegated mode, so each call runs as the user whose token it carries."""
    if settings.mcp_url:
        import httpx
        from mcp.client.streamable_http import streamable_http_client

        headers = {"Authorization": f"Bearer {settings.mcp_token}"} if settings.mcp_token else {}
        http = httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(30, read=120))
        return streamable_http_client(settings.mcp_url, http_client=http)
    return StdioServerParameters(command=settings.mcp_command, env={
        "HORILLA_URL": settings.horilla_url, "HORILLA_MCP_DELEGATED": "1"})


def create_app(settings: Settings | None = None, *, storage: Storage | None = None,
               horilla=None, toolbox: ToolBox | None = None, model: ModelFn | None = None,
               store: SettingsStore | None = None,
               model_fetcher: Fetcher | None = None) -> FastAPI:
    """Tests pass fakes for `horilla` (login), `toolbox` (MCP), `model`, and `model_fetcher`."""
    settings = settings or Settings.from_env()
    storage = storage or make_storage(settings)
    horilla = horilla or HorillaAuth(settings.horilla_url)
    sessions = SessionManager(storage, horilla, admin_users=settings.admin_users,
                              idle_timeout=settings.session_idle_minutes * 60,
                              max_sessions=settings.max_sessions)
    fetcher: Fetcher | None = model_fetcher or (fetch_provider_models if model is None else None)
    state: dict = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            await storage.setup()
            stack.push_async_callback(storage.close)
            settings_store = store or SettingsStore(
                storage, default_settings(settings.model, settings.effort))
            if fetcher is not None:
                try:
                    await sync_available_models(settings_store, fetcher=fetcher)
                except Exception as e:
                    log.warning("Initial model discovery skipped (%s)", e)
            tools = toolbox
            if tools is None:
                transport = mcp_transport(settings)
                client = ThreadedClient(transport) if needs_own_loop(transport) else Client(transport)
                mcp = await stack.enter_async_context(client)
                retriever = make_retriever(settings, storage, settings_store)
                if isinstance(retriever, PgVectorRetriever):
                    await retriever.setup()
                tools = await ToolBox(mcp, retriever).load()
            state["store"] = settings_store
            state["agent"] = Agent(model or ModelRouter(settings_store, settings), tools, settings,
                                   checkpointer=storage.checkpointer)
            yield
        state.clear()

    app = FastAPI(title="HR Assistant", lifespan=lifespan)
    app.state.sessions = sessions
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"])

    def bearer(request: Request) -> str | None:
        auth = request.headers.get("authorization", "")
        return auth[7:].strip() if auth[:7].lower() == "bearer " else None

    async def current(request: Request) -> Session:
        session = await sessions.get(bearer(request))
        if session is None:
            raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})
        return session

    async def admin(session: Session = Depends(current)) -> Session:
        if not session.user.is_admin:
            raise HTTPException(403, "Only an admin can change Settings.")
        return session

    async def settings_store() -> SettingsStore:
        s = state["store"]
        await asyncio.to_thread(s.reload)  # pick up changes saved by another server
        return s

    async def horilla_user(session: Session) -> dict:
        try:
            user = await sessions.horilla_user(session)
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from None
        if user is None:
            raise HTTPException(401, "Your Horilla session has ended. Sign in again.",
                                headers={"WWW-Authenticate": "Bearer"})

        async def refresh_on_401(stale_token: str) -> dict[str, Any] | None:
            return await sessions.horilla_user(session, stale_token=stale_token)

        return {**user, "refresh": refresh_on_401}

    @app.get("/api/health")
    async def health():
        default = (await settings_store()).get_model(None)
        return {"ok": True, "model": default.label if default else None}

    @app.post("/api/auth/login")
    async def login(req: LoginRequest):
        try:
            token, user = await sessions.login(req.username, req.password)
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from None
        return {"token": token, "user": user.public()}

    @app.get("/api/auth/me")
    async def me(session: Session = Depends(current)):
        return session.user.public()

    @app.post("/api/auth/logout", status_code=204)
    async def logout(request: Request):
        if token := bearer(request):
            await sessions.logout(token)
        return Response(status_code=204)

    @app.get("/api/settings")
    async def get_settings(_: Session = Depends(current)):
        return (await settings_store()).public()

    @app.put("/api/settings")
    async def put_settings(payload: dict = Body(...), _: Session = Depends(admin)):
        s = state["store"]
        before_cfg = {k: s.provider_config(k) for k in PROVIDERS}
        before_ok = {k: s.is_configured(k) for k in PROVIDERS}
        try:
            saved = await asyncio.to_thread(s.update, payload)
        except SettingsError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
        if fetcher is not None:
            changed = {
                k for k in PROVIDERS
                if s.is_configured(k)
                and (k != "ollama" or bool(s.provider_config("ollama").get("base_url")))
                and (
                    s.provider_config(k) != before_cfg[k]
                    or not any(m.provider == k for m in s.models())
                )
            }
            removed = {k for k in PROVIDERS if before_ok[k] and not s.is_configured(k)}
            if changed or removed:
                saved, _ = await sync_available_models(
                    s,
                    providers=changed,
                    removed_providers=removed,
                    fetcher=fetcher,
                )
        return saved

    @app.post("/api/settings/sync")
    async def sync_settings_models(_: Session = Depends(admin)):
        s = state["store"]
        await asyncio.to_thread(s.reload, True)
        data, warnings = await sync_available_models(
            s, fetcher=fetcher or fetch_provider_models
        )
        return {**data, "warnings": warnings}

    @app.post("/api/chat")
    async def chat(req: ChatRequest, session: Session = Depends(current)):
        thread_id = req.thread_id or uuid.uuid4().hex
        if not await storage.claim_thread(thread_id, session.user.username, thread_title(req.message)):
            raise HTTPException(404, "Conversation not found.")
        user = await horilla_user(session)
        await settings_store()
        return _sse(state["agent"].chat(thread_id, req.message, req.model_id, user=user))

    async def own_thread(thread_id: str, session: Session) -> None:
        if await storage.thread_owner(thread_id) != session.user.username:
            raise HTTPException(404, "Conversation not found.")

    @app.get("/api/handbook/{section_id}")
    async def handbook_section(section_id: str, _: Session = Depends(current)):
        chunk = state["agent"].toolbox.retriever.get(section_id)
        if inspect.isawaitable(chunk):
            chunk = await chunk
        if chunk is None:
            raise HTTPException(404, "No such handbook section.")
        return {"id": chunk.id, "section": chunk.section, "text": chunk.text}

    @app.get("/api/conversations")
    async def conversations(session: Session = Depends(current)):
        threads = await storage.list_threads(session.user.username)
        return {"conversations": [{"id": t.id, "title": t.title or "Untitled",
                                   "updated_at": t.updated_at} for t in threads]}

    @app.get("/api/conversations/{thread_id}")
    async def conversation(thread_id: str, session: Session = Depends(current)):
        await own_thread(thread_id, session)
        return await state["agent"].history(thread_id)

    @app.delete("/api/conversations/{thread_id}", status_code=204)
    async def delete_conversation(thread_id: str, session: Session = Depends(current)):
        await own_thread(thread_id, session)
        await storage.delete_thread(thread_id)
        return Response(status_code=204)

    @app.post("/api/chat/{thread_id}/confirm")
    async def confirm(thread_id: str, req: ConfirmRequest, session: Session = Depends(current)):
        await own_thread(thread_id, session)
        user = await horilla_user(session)
        await settings_store()
        return _sse(state["agent"].confirm(thread_id, req.approved, user=user))

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="HR Assistant API")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8100")))
    args = parser.parse_args()
    settings = Settings.from_env()
    loop = "auto"
    if sys.platform == "win32" and settings.database_url:
        loop = "asyncio:SelectorEventLoop"  # psycopg's async driver can't use Windows' Proactor loop
    uvicorn.run(create_app(settings), host=args.host, port=args.port, loop=loop)


if __name__ == "__main__":
    main()
