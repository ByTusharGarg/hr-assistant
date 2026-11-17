"""HTTP API: chat with the agent over Server-Sent Events.

POST /api/chat                      {"message": "...", "thread_id"?, "model_id"?}
POST /api/chat/{thread_id}/confirm  {"approved": true|false}
GET  /api/settings                  providers (without secrets) and models
PUT  /api/settings                  save providers, keys and models
GET  /api/health

Both chat endpoints stream `data: <json>` events: thread, model (which model is
answering), text, tool_start, tool_end, tool_skipped, confirm (an action awaits
approval), retry, error, done.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from mcp import Client, StdioServerParameters
from pydantic import BaseModel, Field

from .agent import Agent
from .config import Settings
from .handbook import KeywordRetriever
from .llm import ModelRouter
from .models import SettingsError, SettingsStore, default_settings
from .tools import ToolBox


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


def create_app(settings: Settings | None = None, agent: Agent | None = None,
               store: SettingsStore | None = None) -> FastAPI:
    """Pass `agent` to skip startup wiring (tests); otherwise the app starts horilla-mcp
    as a subprocess, loads the handbook and builds the agent on startup."""
    settings = settings or Settings.from_env()
    store = store or SettingsStore(settings.settings_path, default_settings(settings.model, settings.effort))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            if agent is not None:
                app.state.agent = agent
            else:
                params = StdioServerParameters(command=settings.mcp_command, env=settings.mcp_env or None)
                mcp = await stack.enter_async_context(Client(params))
                retriever = KeywordRetriever.from_file(settings.handbook_path)
                toolbox = await ToolBox(mcp, retriever).load()
                app.state.agent = Agent(ModelRouter(store, settings), toolbox, settings)
            yield

    app = FastAPI(title="HR Assistant", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["*"])

    @app.get("/api/health")
    async def health():
        default = store.get_model(None)
        return {"ok": True, "model": default.label if default else None}

    @app.get("/api/settings")
    async def get_settings():
        return store.public()

    @app.put("/api/settings")
    async def put_settings(payload: dict = Body(...)):
        try:
            return store.update(payload)
        except SettingsError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None

    @app.post("/api/chat")
    async def chat(req: ChatRequest):
        return _sse(app.state.agent.chat(req.thread_id, req.message, req.model_id))

    @app.post("/api/chat/{thread_id}/confirm")
    async def confirm(thread_id: str, req: ConfirmRequest):
        return _sse(app.state.agent.confirm(thread_id, req.approved))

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
