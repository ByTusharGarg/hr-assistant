"""Sign-in and per-user sessions, offline: fake Horilla logins and fake agents."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import httpx
import pytest

from hr_assistant.api import create_app, mcp_session_opener
from hr_assistant.auth import AuthError, HorillaAuth, Login, SessionManager, User
from hr_assistant.config import BACKEND_DIR, Settings
from hr_assistant.handbook import KeywordRetriever
from hr_assistant.models import SettingsStore

from test_agent import FakeModel, make_agent, text, tool_use

pytestmark = pytest.mark.anyio

PASSWORD = "Horilla@Demo1"
EMPLOYEES = {"admin": (1, "Adam Admin", "hrexec"), "emma.lee": (7, "Emma Lee", "employee")}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeHorilla:
    def __init__(self):
        self.logouts: list[str] = []

    async def login(self, username, password):
        if username not in EMPLOYEES or password != PASSWORD:
            raise AuthError("Wrong username or password.")
        emp_id, name, role = EMPLOYEES[username]
        return Login(access=f"a-{username}", refresh=f"r-{username}",
                     employee={"id": emp_id, "full_name": name}, role=role)

    async def logout(self, refresh):
        self.logouts.append(refresh)


class Harness:
    """An app whose sessions each get a scripted agent; records what was opened and closed."""

    def __init__(self, store, model_turns=(), fail_open=False, idle_timeout=3600):
        self.horilla = FakeHorilla()
        self.opened: list[tuple[str, str]] = []
        self.closed: list[str] = []
        self.model_turns = model_turns
        self.fail_open = fail_open
        self.sessions = SessionManager(self.horilla.login, self.horilla.logout, self.open,
                                       admin_users={"admin"}, idle_timeout=idle_timeout)
        self.app = create_app(Settings(), store=store, sessions=self.sessions)

    async def open(self, user, login):
        if self.fail_open:
            raise RuntimeError("horilla-mcp failed to start")
        self.opened.append((user.username, login.access))
        agent, _ = await make_agent(FakeModel(*self.model_turns),
                                    KeywordRetriever.from_file(BACKEND_DIR / "data" / "handbook.md"))

        async def close():
            self.closed.append(user.username)
        return agent, close

    def client(self):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t")


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "settings.json")


async def sign_in(c, username, password=PASSWORD):
    r = await c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def sse(r):
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


async def test_login_returns_user_and_never_the_horilla_tokens(store):
    h = Harness(store)
    async with h.client() as c:
        r = await c.post("/api/auth/login", json={"username": "emma.lee", "password": PASSWORD})
        body = r.json()
        assert body["user"] == {"username": "emma.lee", "name": "Emma Lee", "employee_id": 7,
                                "role": "employee", "is_admin": False}
        assert "a-emma.lee" not in r.text and "r-emma.lee" not in r.text
        me = await c.get("/api/auth/me", headers={"Authorization": f"Bearer {body['token']}"})
        assert me.json()["name"] == "Emma Lee"
    assert h.opened == [("emma.lee", "a-emma.lee")]  # the session runs with Emma's own token


async def test_wrong_password_is_401(store):
    h = Harness(store)
    async with h.client() as c:
        r = await c.post("/api/auth/login", json={"username": "emma.lee", "password": "nope"})
    assert r.status_code == 401 and r.json()["detail"] == "Wrong username or password."
    assert h.opened == []


@pytest.mark.parametrize("method,path,body", [
    ("get", "/api/auth/me", None),
    ("get", "/api/settings", None),
    ("put", "/api/settings", {"models": []}),
    ("post", "/api/chat", {"message": "hi"}),
    ("post", "/api/chat/t1/confirm", {"approved": True}),
])
async def test_endpoints_need_sign_in(store, method, path, body):
    h = Harness(store)
    async with h.client() as c:
        kwargs = {"json": body} if body is not None else {}
        r = await getattr(c, method)(path, **kwargs)
        r2 = await getattr(c, method)(path, headers={"Authorization": "Bearer made-up"}, **kwargs)
    assert r.status_code == 401 and r2.status_code == 401
    assert (await h.client().get("/api/health")).status_code == 200  # health stays public


async def test_settings_are_readable_by_all_but_saved_only_by_admins(store):
    h = Harness(store)
    update = {"providers": {"openai": {"api_key": "sk-openai-9876"}},
              "models": [{"id": "gpt", "label": "GPT", "provider": "openai", "model": "gpt-5"}],
              "default_model": "gpt"}
    async with h.client() as c:
        emma, admin = await sign_in(c, "emma.lee"), await sign_in(c, "admin")
        denied = await c.put("/api/settings", json=update, headers=emma)
        assert denied.status_code == 403
        r = await c.put("/api/settings", json=update, headers=admin)
        assert r.status_code == 200 and "sk-openai-9876" not in r.text
        got = (await c.get("/api/settings", headers=emma)).json()
        assert got == r.json() and got["default_model"] == "gpt"
        bad = await c.put("/api/settings", json={"models": []}, headers=admin)
        assert bad.status_code == 422 and "at least one model" in bad.json()["detail"]
        assert (await c.get("/api/health")).json() == {"ok": True, "model": "GPT"}


async def test_each_user_has_their_own_conversations(store):
    h = Harness(store, model_turns=[[tool_use("t1", "apply_leave", {"leave_type_id": 1})]])
    async with h.client() as c:
        emma, admin = await sign_in(c, "emma.lee"), await sign_in(c, "admin")
        r = await c.post("/api/chat", json={"message": "apply", "thread_id": "th1"}, headers=emma)
        assert any(e["type"] == "confirm" for e in sse(r))
        # Another user can't approve (or read) Emma's pending action, even with her thread id.
        r = await c.post("/api/chat/th1/confirm", json={"approved": True}, headers=admin)
        assert sse(r)[1] == {"type": "error", "message": "Nothing is waiting for confirmation."}


async def test_logout_ends_the_session_and_the_horilla_token(store):
    h = Harness(store, model_turns=[[text("hi")]])
    async with h.client() as c:
        emma = await sign_in(c, "emma.lee")
        assert (await c.post("/api/auth/logout", headers=emma)).status_code == 204
        assert (await c.get("/api/auth/me", headers=emma)).status_code == 401
    assert h.closed == ["emma.lee"] and h.horilla.logouts == ["r-emma.lee"]


async def test_idle_sessions_expire(store):
    h = Harness(store, idle_timeout=0)
    async with h.client() as c:
        emma = await sign_in(c, "emma.lee")
        assert (await c.get("/api/auth/me", headers=emma)).status_code == 401
        await sign_in(c, "admin")  # the next login clears expired sessions
    assert h.closed == ["emma.lee"]


async def test_shutdown_closes_every_session(store):
    h = Harness(store)
    async with h.app.router.lifespan_context(h.app):
        async with h.client() as c:
            await sign_in(c, "emma.lee")
            await sign_in(c, "admin")
    assert sorted(h.closed) == ["admin", "emma.lee"]


async def test_session_that_fails_to_start_gives_503_and_releases_the_token(store):
    h = Harness(store, fail_open=True)
    async with h.client() as c:
        r = await c.post("/api/auth/login", json={"username": "emma.lee", "password": PASSWORD})
    assert r.status_code == 503 and "could not start" in r.json()["detail"]
    assert h.horilla.logouts == ["r-emma.lee"] and len(h.sessions) == 0


# ---- Horilla's auth endpoints ----------------------------------------------------


def horilla_responding(status, body=None):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(status, json=body or {})
    return HorillaAuth("http://horilla.test/", transport=httpx.MockTransport(handler)), seen


async def test_horilla_login_parses_role_and_maps_errors():
    auth, seen = horilla_responding(200, {"access": "A", "refresh": "R", "employee": {"id": 9},
                                          "capabilities": {"role": "manager"}})
    login = await auth.login("christopher.miller@horilla.com", PASSWORD)
    assert (login.access, login.refresh, login.role) == ("A", "R", "manager")
    assert str(seen[0].url) == "http://horilla.test/api/auth/login/"
    for status, message in [(401, "Wrong username"), (403, "locked"), (429, "Too many"), (500, "failed")]:
        auth, _ = horilla_responding(status)
        with pytest.raises(AuthError, match=message):
            await auth.login("x", "y")


# ---- the real horilla-mcp process -------------------------------------------------


async def test_opener_starts_and_stops_a_real_horilla_mcp_process(store):
    """Spawns the installed horilla-mcp with token env vars (listing tools needs no Horilla)."""
    settings = Settings()
    if not Path(settings.mcp_command).is_file() and not shutil.which(settings.mcp_command):
        pytest.skip("horilla-mcp is not installed")
    open_session = mcp_session_opener(settings, store, KeywordRetriever.from_file(settings.handbook_path))
    user = User("emma.lee", "Emma Lee", 7, "employee", False)
    agent, close = await open_session(user, Login("access", "refresh", {"id": 7}, "employee"))
    try:
        names = {d["name"] for d in agent.toolbox.definitions}
        assert {"apply_leave", "get_my_leave_balance", "search_handbook"} <= names
    finally:
        await close()
