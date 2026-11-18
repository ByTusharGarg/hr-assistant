"""HTTP API: sign in, then chat with the agent over Server-Sent Events.

POST /api/auth/login                {"username", "password"} -> {"token", "user"}
GET  /api/auth/me                   the signed-in user
POST /api/auth/logout
POST /api/chat                      {"message": "...", "thread_id"?, "model_id"?}
POST /api/chat/{thread_id}/confirm  {"approved": true|false}
GET  /api/settings                  providers (without secrets) and models
PUT  /api/settings                  save providers, keys and models (admins only)
GET  /api/health                    (no sign-in needed)

Everything except login and health needs `Authorization: Bearer <token>`.
Both chat endpoints stream `data: <json>` events: thread, model (which model is
answering), text, tool_start, tool_end, tool_skipped, confirm (an action awaits
approval), retry, error, done.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from mcp import Client, StdioServerParameters
from pydantic import BaseModel, Field

from .agent import Agent
from .auth import AuthError, HorillaAuth, Login, OpenSession, Session, SessionManager, User
from .config import Settings
from .handbook import KeywordRetriever, Retriever
from .llm import ModelRouter
from .models import SettingsError, SettingsStore, default_settings
from .tools import ToolBox

log = logging.getLogger(__name__)


class LoginRequest(BaseModel):
    username: str = Field(max_length=150)
    password: str = Field(max_length=256)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = Field(default=None, max_length=64)
    model_id: str | None = Field(default=None, max_length=64)


class ConfirmRequest(BaseModel):
    approved: bool


def _sse(events: AsyncIterator[dict]) -> StreamingResponse:
    async def body():
        async for event in events:
            yield f"data: {json.dumps(event)}\n\n"
    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def mcp_session_opener(settings: Settings, store: SettingsStore, retriever: Retriever) -> OpenSession:
    """Start horilla-mcp for one signed-in user, with that user's Horilla tokens, and build
    their agent. The MCP client runs in a task of its own because its context must be
    entered and exited in the same task, and a session ends in a different request."""
    router = ModelRouter(store, settings)

    async def open_session(user: User, login: Login):
        env = {
            "HORILLA_URL": settings.horilla_url,
            "HORILLA_ACCESS_TOKEN": login.access,
            "HORILLA_REFRESH_TOKEN": login.refresh or "",
            "HORILLA_EMPLOYEE": json.dumps(login.employee or {}),
        }
        params = StdioServerParameters(command=settings.mcp_command, env=env)
        ready: asyncio.Future[Agent] = asyncio.get_running_loop().create_future()
        stop = asyncio.Event()

        async def run() -> None:
            try:
                async with Client(params) as mcp:
                    toolbox = await ToolBox(mcp, retriever).load()
                    ready.set_result(Agent(router, toolbox, settings))
                    await stop.wait()
            except Exception as e:
                if not ready.done():
                    ready.set_exception(e)
                else:
                    log.exception("horilla-mcp session for %s ended with an error", user.username)

        task = asyncio.create_task(run(), name=f"mcp:{user.username}")
        try:
            agent = await ready
        except BaseException:
            task.cancel()
            raise

        async def close() -> None:
            stop.set()
            try:
                await asyncio.wait_for(task, timeout=10)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()

        return agent, close

    return open_session


def create_app(settings: Settings | None = None, *, store: SettingsStore | None = None,
               sessions: SessionManager | None = None) -> FastAPI:
    """Pass `sessions` (with fake login and session factories) to run without Horilla (tests)."""
    settings = settings or Settings.from_env()
    store = store or SettingsStore(settings.settings_path, default_settings(settings.model, settings.effort))
    if sessions is None:
        horilla = HorillaAuth(settings.horilla_url)
        retriever = KeywordRetriever.from_file(settings.handbook_path)
        sessions = SessionManager(horilla.login, horilla.logout,
                                  mcp_session_opener(settings, store, retriever),
                                  admin_users=settings.admin_users,
                                  idle_timeout=settings.session_idle_minutes * 60,
                                  max_sessions=settings.max_sessions)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await sessions.close_all()

    app = FastAPI(title="HR Assistant", lifespan=lifespan)
    app.state.sessions = sessions
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["*"])

    def bearer(request: Request) -> str | None:
        auth = request.headers.get("authorization", "")
        return auth[7:].strip() if auth[:7].lower() == "bearer " else None

    def current(request: Request) -> Session:
        session = sessions.get(bearer(request))
        if session is None:
            raise HTTPException(401, "Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})
        return session

    def admin(session: Session = Depends(current)) -> Session:
        if not session.user.is_admin:
            raise HTTPException(403, "Only an admin can change Settings.")
        return session

    @app.get("/api/health")
    async def health():
        default = store.get_model(None)
        return {"ok": True, "model": default.label if default else None}

    @app.post("/api/auth/login")
    async def login(req: LoginRequest):
        try:
            session = await sessions.login(req.username, req.password)
        except AuthError as e:
            raise HTTPException(e.status, str(e)) from None
        return {"token": session.token, "user": session.user.public()}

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
        return store.public()

    @app.put("/api/settings")
    async def put_settings(payload: dict = Body(...), _: Session = Depends(admin)):
        try:
            return store.update(payload)
        except SettingsError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None

    @app.post("/api/chat")
    async def chat(req: ChatRequest, session: Session = Depends(current)):
        return _sse(session.agent.chat(req.thread_id, req.message, req.model_id))

    @app.post("/api/chat/{thread_id}/confirm")
    async def confirm(thread_id: str, req: ConfirmRequest, session: Session = Depends(current)):
        return _sse(session.agent.confirm(thread_id, req.approved))

    return app


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="HR Assistant API")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8100")))
    args = parser.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
