"""Sign-in, sessions, per-user tool calls and shared state, offline.

A fake Horilla handles login, refresh and logout; a fake MCP session records which
user's token each tool call carried. The Postgres tests run only when TEST_DATABASE_URL
points at a database (they use their own schema, hr_assistant_test, and drop it first).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import time

import httpx
import pytest

from hr_assistant.api import create_app
from hr_assistant.auth import AuthError, HorillaAuth, Login
from hr_assistant.config import BACKEND_DIR, Settings
from hr_assistant.handbook import KeywordRetriever
from hr_assistant.models import SettingsStore
from hr_assistant.storage import MemoryStorage, PostgresStorage
from hr_assistant.tools import DELEGATED_TOKEN, ToolBox

from test_agent import FakeMCP, FakeModel, text, tool_use

pytestmark = pytest.mark.anyio

PASSWORD = "Horilla@Demo1"
EMPLOYEES = {"admin": (1, "Adam Admin", "hrexec"), "emma.lee": (8, "Emma Lee", "employee")}
APPLY = [tool_use("t1", "apply_leave", {"leave_type_id": 1, "start_date": "2026-12-15"})]


@pytest.fixture
def anyio_backend():
    return "asyncio"


def jwt(subject: str, ttl: float) -> str:
    """A token shaped like Horilla's, expiring in `ttl` seconds (signature not checked here)."""
    body = base64.urlsafe_b64encode(json.dumps({"sub": subject, "exp": time.time() + ttl}).encode())
    return f"h.{body.decode().rstrip('=')}.s"


class FakeHorilla:
    def __init__(self, access_ttl: float = 3600):
        self.access_ttl = access_ttl
        self.logouts: list[str] = []
        self.refreshes: list[str] = []
        self.refresh_fails = False
        self.counter = 0

    async def login(self, username, password):
        if username not in EMPLOYEES or password != PASSWORD:
            raise AuthError("Wrong username or password.")
        emp_id, name, role = EMPLOYEES[username]
        return Login(access=jwt(username, self.access_ttl), refresh=f"r-{username}-0",
                     employee={"id": emp_id, "full_name": name}, role=role)

    async def refresh(self, refresh_token):
        self.refreshes.append(refresh_token)
        if self.refresh_fails:
            raise AuthError("Your Horilla session has ended. Sign in again.")
        self.counter += 1
        user = refresh_token.split("-")[1] if refresh_token.count("-") >= 2 else "x"
        return jwt(f"{user}#{self.counter}", 3600), f"r-{user}-{self.counter}"

    async def logout(self, refresh_token):
        self.logouts.append(refresh_token)


async def make_toolbox(mcp):
    return await ToolBox(mcp, KeywordRetriever.from_file(BACKEND_DIR / "data" / "handbook.md")).load()


class Harness:
    """One app (one API server) over a given storage."""

    def __init__(self, storage, store, *turns, horilla=None, idle_minutes=480, mcp=None):
        self.horilla = horilla or FakeHorilla()
        self.mcp = mcp or FakeMCP()
        self.model = FakeModel(*turns)
        self.storage = storage
        settings = Settings()
        settings.session_idle_minutes = idle_minutes
        self.toolbox = None
        self.app = None
        self._args = (settings, store)

    async def __aenter__(self):
        settings, store = self._args
        self.toolbox = await make_toolbox(self.mcp)
        self.app = create_app(settings, storage=self.storage, horilla=self.horilla,
                              toolbox=self.toolbox, model=self.model, store=store)
        self._lifespan = self.app.router.lifespan_context(self.app)
        await self._lifespan.__aenter__()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://t")
        return self

    async def __aexit__(self, *exc):
        await self.client.aclose()
        await self._lifespan.__aexit__(*exc)

    async def sign_in(self, username, password=PASSWORD):
        r = await self.client.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "settings.json")


@pytest.fixture
def memory():
    return MemoryStorage()


def sse(r):
    return [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]


# ---- sign-in -------------------------------------------------------------------------


async def test_login_returns_user_and_never_the_horilla_tokens(memory, store):
    async with Harness(memory, store) as h:
        r = await h.client.post("/api/auth/login", json={"username": "emma.lee", "password": PASSWORD})
        body = r.json()
        assert body["user"] == {"username": "emma.lee", "name": "Emma Lee", "employee_id": 8,
                                "role": "employee", "is_admin": False}
        assert "r-emma.lee" not in r.text and "h." not in r.text
        me = await h.client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['token']}"})
        assert me.json()["name"] == "Emma Lee"
    record = next(iter(memory._sessions.values()))
    assert body["token"] not in json.dumps(record.user)  # only a hash of the session token is kept


async def test_wrong_password_is_401(memory, store):
    async with Harness(memory, store) as h:
        r = await h.client.post("/api/auth/login", json={"username": "emma.lee", "password": "nope"})
    assert r.status_code == 401 and r.json()["detail"] == "Wrong username or password."


@pytest.mark.parametrize("method,path,body", [
    ("get", "/api/auth/me", None),
    ("get", "/api/settings", None),
    ("put", "/api/settings", {"models": []}),
    ("post", "/api/chat", {"message": "hi"}),
    ("post", "/api/chat/t1/confirm", {"approved": True}),
    ("get", "/api/conversations", None),
    ("get", "/api/handbook/leave-carry-forward", None),
    ("get", "/api/conversations/t1", None),
    ("delete", "/api/conversations/t1", None),
])
async def test_endpoints_need_sign_in(memory, store, method, path, body):
    async with Harness(memory, store) as h:
        kwargs = {"json": body} if body is not None else {}
        r = await getattr(h.client, method)(path, **kwargs)
        r2 = await getattr(h.client, method)(path, headers={"Authorization": "Bearer made-up"}, **kwargs)
        assert r.status_code == 401 and r2.status_code == 401
        assert (await h.client.get("/api/health")).status_code == 200  # health stays public


async def test_settings_are_readable_by_all_but_saved_only_by_admins(memory, store):
    update = {"providers": {"openai": {"api_key": "sk-openai-9876"}},
              "models": [{"id": "gpt", "label": "GPT", "provider": "openai", "model": "gpt-5"}],
              "default_model": "gpt"}
    async with Harness(memory, store) as h:
        emma, admin = await h.sign_in("emma.lee"), await h.sign_in("admin")
        assert (await h.client.put("/api/settings", json=update, headers=emma)).status_code == 403
        r = await h.client.put("/api/settings", json=update, headers=admin)
        assert r.status_code == 200 and "sk-openai-9876" not in r.text
        got = (await h.client.get("/api/settings", headers=emma)).json()
        assert got == r.json() and got["default_model"] == "gpt"
        bad = await h.client.put("/api/settings", json={"models": []}, headers=admin)
        assert bad.status_code == 422 and "at least one model" in bad.json()["detail"]
        assert (await h.client.get("/api/health")).json() == {"ok": True, "model": "GPT"}


# ---- acting as the signed-in user ----------------------------------------------------------


async def test_tool_calls_carry_the_signed_in_users_own_token(memory, store):
    turns = ([tool_use("b1", "get_my_leave_balance", {})], [text("You have 4 days.")])
    async with Harness(memory, store, *turns) as h:
        emma = await h.sign_in("emma.lee")
        r = await h.client.post("/api/chat", json={"message": "balance?"}, headers=emma)
        assert {"type": "text", "text": "You have 4 days."} in sse(r)
    meta = h.mcp.metas[-1]
    assert json.loads(base64.urlsafe_b64decode(meta[DELEGATED_TOKEN].split(".")[1] + "=="))["sub"] == "emma.lee"
    assert meta["horilla-mcp/employee"] == {"id": 8, "full_name": "Emma Lee"}


async def test_conversations_are_private_to_their_owner(memory, store):
    async with Harness(memory, store, APPLY) as h:
        emma, admin = await h.sign_in("emma.lee"), await h.sign_in("admin")
        r = await h.client.post("/api/chat", json={"message": "apply", "thread_id": "th1"}, headers=emma)
        assert any(e["type"] == "confirm" for e in sse(r))
        # Another user can neither continue Emma's conversation nor approve her pending action.
        assert (await h.client.post("/api/chat", json={"message": "hi", "thread_id": "th1"},
                                    headers=admin)).status_code == 404
        assert (await h.client.post("/api/chat/th1/confirm", json={"approved": True},
                                    headers=admin)).status_code == 404
    assert h.mcp.calls == []


async def test_conversations_are_listed_and_reloaded_for_their_owner_only(memory, store):
    turns = ([tool_use("b1", "get_my_leave_balance", {})], [text("You have 4 days.")], APPLY)
    async with Harness(memory, store, *turns) as h:
        emma, admin = await h.sign_in("emma.lee"), await h.sign_in("admin")
        await h.client.post("/api/chat", json={"message": "How much   leave do I have?", "thread_id": "a1"},
                            headers=emma)
        await h.client.post("/api/chat", json={"message": "Apply for leave on " + "the 15th " * 20,
                                               "thread_id": "a2"}, headers=emma)
        listed = (await h.client.get("/api/conversations", headers=emma)).json()["conversations"]
        assert [c["id"] for c in listed] == ["a2", "a1"]  # newest first
        assert listed[1]["title"] == "How much leave do I have?"
        assert len(listed[0]["title"]) <= 81 and listed[0]["title"].endswith("…")

        # Reloading a conversation gives back what the UI showed, without the date note.
        a1 = (await h.client.get("/api/conversations/a1", headers=emma)).json()
        assert a1["turns"] == [
            {"role": "user", "text": "How much   leave do I have?"},
            {"role": "assistant", "parts": [
                {"kind": "tool", "id": "b1", "name": "get_my_leave_balance", "input": {}, "status": "done"},
                {"kind": "text", "text": "You have 4 days."}]},
        ]
        assert a1["pending"] is None
        # A conversation waiting for approval comes back with its card.
        a2 = (await h.client.get("/api/conversations/a2", headers=emma)).json()
        assert a2["pending"] == [{"id": "t1", "name": "apply_leave",
                                  "input": {"leave_type_id": 1, "start_date": "2026-12-15"}}]
        assert a2["turns"][1]["parts"][0]["status"] == "pending"

        # Nobody else sees them.
        assert (await h.client.get("/api/conversations", headers=admin)).json() == {"conversations": []}
        assert (await h.client.get("/api/conversations/a1", headers=admin)).status_code == 404
        assert (await h.client.delete("/api/conversations/a1", headers=admin)).status_code == 404

        # Deleting removes it from the list and its history.
        assert (await h.client.delete("/api/conversations/a1", headers=emma)).status_code == 204
        listed = (await h.client.get("/api/conversations", headers=emma)).json()["conversations"]
        assert [c["id"] for c in listed] == ["a2"]
        assert (await h.client.get("/api/conversations/a1", headers=emma)).status_code == 404


async def test_cited_handbook_sections_can_be_opened(memory, store):
    async with Harness(memory, store) as h:
        emma = await h.sign_in("emma.lee")
        r = await h.client.get("/api/handbook/leave-carry-forward", headers=emma)
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "leave-carry-forward" and body["section"] == "Leave > Carry forward"
        assert "carried forward" in body["text"].lower()
        assert (await h.client.get("/api/handbook/no-such-section", headers=emma)).status_code == 404


async def test_reloaded_conversation_marks_declined_actions(memory, store):
    async with Harness(memory, store, APPLY, [text("OK, I won't apply.")]) as h:
        emma = await h.sign_in("emma.lee")
        await h.client.post("/api/chat", json={"message": "apply", "thread_id": "d1"}, headers=emma)
        await h.client.post("/api/chat/d1/confirm", json={"approved": False}, headers=emma)
        turns = (await h.client.get("/api/conversations/d1", headers=emma)).json()["turns"]
    assert turns[1]["parts"][0]["status"] == "skipped"
    assert turns[1]["parts"][-1] == {"kind": "text", "text": "OK, I won't apply."}


async def test_expiring_access_token_is_renewed_before_the_call(memory, store):
    horilla = FakeHorilla(access_ttl=30)  # inside the renewal margin
    turns = ([tool_use("b1", "get_my_leave_balance", {})], [text("ok")])
    async with Harness(memory, store, *turns, horilla=horilla) as h:
        emma = await h.sign_in("emma.lee")
        await h.client.post("/api/chat", json={"message": "balance?"}, headers=emma)
    assert horilla.refreshes == ["r-emma.lee-0"]
    sub = json.loads(base64.urlsafe_b64decode(h.mcp.metas[-1][DELEGATED_TOKEN].split(".")[1] + "=="))["sub"]
    assert sub == "emma.lee#1"
    record = next(iter(memory._sessions.values()))
    assert record.tokens.refresh == "r-emma.lee-1"  # the rotated refresh token was kept


async def test_failed_renewal_signs_the_user_out(memory, store):
    horilla = FakeHorilla(access_ttl=30)
    horilla.refresh_fails = True
    async with Harness(memory, store, [text("hi")], horilla=horilla) as h:
        emma = await h.sign_in("emma.lee")
        r = await h.client.post("/api/chat", json={"message": "hi"}, headers=emma)
        assert r.status_code == 401 and "Sign in again" in r.json()["detail"]
        assert (await h.client.get("/api/auth/me", headers=emma)).status_code == 401


async def test_concurrent_requests_renew_the_token_once(memory, store):
    horilla = FakeHorilla(access_ttl=30)
    async with Harness(memory, store, horilla=horilla) as h:
        emma = await h.sign_in("emma.lee")
        session = await h.app.state.sessions.get(emma["Authorization"][7:])
        users = await asyncio.gather(*(h.app.state.sessions.horilla_user(session) for _ in range(5)))
    assert len(horilla.refreshes) == 1 and len({u["token"] for u in users}) == 1


async def test_logout_ends_the_session_and_the_horilla_token(memory, store):
    async with Harness(memory, store) as h:
        emma = await h.sign_in("emma.lee")
        assert (await h.client.post("/api/auth/logout", headers=emma)).status_code == 204
        assert (await h.client.get("/api/auth/me", headers=emma)).status_code == 401
    assert h.horilla.logouts == ["r-emma.lee-0"]


async def test_idle_sessions_expire(memory, store):
    async with Harness(memory, store, idle_minutes=0) as h:
        emma = await h.sign_in("emma.lee")
        await asyncio.sleep(0.01)
        assert (await h.client.get("/api/auth/me", headers=emma)).status_code == 401
    assert h.horilla.logouts == ["r-emma.lee-0"]


# ---- Horilla's auth endpoints ------------------------------------------------------------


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


async def test_horilla_refresh_returns_rotated_tokens():
    auth, seen = horilla_responding(200, {"access": "A2", "refresh": "R2"})
    assert await auth.refresh("R1") == ("A2", "R2")
    assert json.loads(seen[0].content) == {"refresh": "R1"}
    auth, _ = horilla_responding(401)
    with pytest.raises(AuthError, match="Sign in again") as exc:
        await auth.refresh("R1")
    assert exc.value.status == 401
    for status in (429, 502, 503):
        auth, _ = horilla_responding(status)
        with pytest.raises(AuthError) as exc:
            await auth.refresh("R1")
        assert exc.value.status == (429 if status == 429 else 502)


async def test_transient_refresh_failure_preserves_session(memory, store):
    class FlakyHorilla(FakeHorilla):
        async def refresh(self, refresh_token):
            self.refreshes.append(refresh_token)
            raise AuthError("Could not reach Horilla.", 503)

    horilla = FlakyHorilla(access_ttl=30)
    async with Harness(memory, store, [text("ok")], horilla=horilla) as h:
        emma = await h.sign_in("emma.lee")
        r = await h.client.post("/api/chat", json={"message": "hi"}, headers=emma)
        assert r.status_code == 503
        # Transient Horilla downtime must NOT sign the user out of HR Assistant.
        assert (await h.client.get("/api/auth/me", headers=emma)).status_code == 200


async def test_tool_401_refreshes_horilla_token_and_retries_once(memory, store):
    class ExpiringMCP(FakeMCP):
        def __init__(self):
            super().__init__()
            self.rejected_first = False

        async def call_tool(self, name, arguments=None, *, meta=None):
            self.metas.append(meta or {})
            self.calls.append((name, arguments))
            if not self.rejected_first:
                self.rejected_first = True
                return type("R", (), {
                    "content": [type("B", (), {"text": "Error executing tool get_my_leave_balance: The Horilla session has expired. Sign in again."})()],
                    "is_error": True,
                })()
            return type("R", (), {
                "content": [type("B", (), {"text": '{"balance": 12}'})()],
                "is_error": False,
            })()

    horilla = FakeHorilla(access_ttl=3600)
    mcp = ExpiringMCP()
    turns = ([tool_use("b1", "get_my_leave_balance", {})], [text("You have 12 days.")])
    async with Harness(memory, store, *turns, horilla=horilla, mcp=mcp) as h:
        emma = await h.sign_in("emma.lee")
        r = await h.client.post("/api/chat", json={"message": "balance?"}, headers=emma)
        assert r.status_code == 200
        assert "12 days" in r.text
    assert horilla.refreshes == ["r-emma.lee-0"]
    assert len(mcp.calls) == 2
    sub1 = json.loads(base64.urlsafe_b64decode(mcp.metas[0][DELEGATED_TOKEN].split(".")[1] + "=="))["sub"]
    sub2 = json.loads(base64.urlsafe_b64decode(mcp.metas[1][DELEGATED_TOKEN].split(".")[1] + "=="))["sub"]
    assert sub1 == "emma.lee" and sub2 == "emma.lee#1"


# ---- several API servers sharing Postgres ------------------------------------------------

TEST_DB = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run the Postgres tests")
SECRET = "test-secret-" + "x" * 32


@pytest.fixture
def pg_backend():
    # psycopg's async driver can't use Windows' default (Proactor) event loop.
    if sys.platform == "win32":
        return "asyncio", {"loop_factory": asyncio.SelectorEventLoop}
    return "asyncio"


@pytest.fixture
def pg_dsn():
    import psycopg

    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS hr_assistant_test CASCADE")
        conn.execute("CREATE SCHEMA hr_assistant_test")
    sep = "&" if "?" in TEST_DB else "?"
    return f"{TEST_DB}{sep}options=-csearch_path%3Dhr_assistant_test"


def run(coro):
    loop = asyncio.SelectorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@needs_db
def test_two_servers_share_sessions_conversations_and_settings(pg_dsn):
    async def scenario():
        a_store, b_store = PostgresStorage(pg_dsn, SECRET), PostgresStorage(pg_dsn, SECRET)
        horilla = FakeHorilla()
        async with Harness(a_store, None, APPLY, horilla=horilla) as a, \
                Harness(b_store, None, [text("Done, request sent.")], horilla=horilla) as b:
            emma = await a.sign_in("emma.lee")
            admin = await b.sign_in("admin")
            # The session made on server A works on server B.
            assert (await b.client.get("/api/auth/me", headers=emma)).json()["name"] == "Emma Lee"
            # Emma asks on A; the approval card comes back from A...
            r = await a.client.post("/api/chat", json={"message": "apply", "thread_id": "th1"}, headers=emma)
            assert any(e["type"] == "confirm" for e in sse(r))
            # ...and she approves through B, which finds the pending action in Postgres.
            r = await b.client.post("/api/chat/th1/confirm", json={"approved": True}, headers=emma)
            events = sse(r)
            assert {"type": "text", "text": "Done, request sent."} in events, events
            assert b.mcp.calls == [("apply_leave", {"leave_type_id": 1, "start_date": "2026-12-15"})]
            # Her conversation is listed, with its pending card resolved, on the other server.
            listed = (await a.client.get("/api/conversations", headers=emma)).json()["conversations"]
            assert [c["id"] for c in listed] == ["th1"]
            history = (await a.client.get("/api/conversations/th1", headers=emma)).json()
            assert history["pending"] is None and history["turns"][-1]["parts"][-1]["text"] == "Done, request sent."
            # Her conversation stays hers on every server.
            assert (await a.client.post("/api/chat/th1/confirm", json={"approved": True},
                                        headers=admin)).status_code == 404
            # Settings saved on B are what A serves.
            update = {"models": [{"id": "gpt", "label": "GPT", "provider": "openai", "model": "gpt-5"}],
                      "default_model": "gpt", "providers": {"openai": {"api_key": "sk-openai-9876"}}}
            assert (await b.client.put("/api/settings", json=update, headers=admin)).status_code == 200
            saved = a_store.load_settings()
            # Sign-out on A ends the session everywhere.
            await a.client.post("/api/auth/logout", headers=emma)
            assert (await b.client.get("/api/auth/me", headers=emma)).status_code == 401
        return saved

    saved = run(scenario())
    assert saved["default_model"] == "gpt" and saved["providers"]["openai"]["api_key"] == "sk-openai-9876"


@needs_db
def test_secrets_are_encrypted_and_tokens_stay_out_of_checkpoints(pg_dsn):
    import psycopg

    async def scenario():
        storage = PostgresStorage(pg_dsn, SECRET)
        async with Harness(storage, None, APPLY) as h:
            emma = await h.sign_in("emma.lee")
            await h.client.post("/api/chat", json={"message": "apply", "thread_id": "th9"}, headers=emma)
            await h.client.put("/api/settings", headers=await h.sign_in("admin"), json={
                "models": [{"id": "gpt", "label": "GPT", "provider": "openai", "model": "gpt-5"}],
                "default_model": "gpt", "providers": {"openai": {"api_key": "sk-openai-9876"}}})

    run(scenario())
    with psycopg.connect(pg_dsn) as conn:
        dump = " ".join(str(row) for table in ("hr_sessions", "hr_settings", "checkpoints",
                                               "checkpoint_blobs", "checkpoint_writes")
                        for row in conn.execute(f"SELECT * FROM {table}").fetchall())
    assert "r-emma.lee-0" not in dump and "sk-openai-9876" not in dump
    assert "h." + "ey" not in dump and "__horilla_user" not in dump
    assert "th9" in dump  # the conversation itself is there


@needs_db
def test_wrong_secret_treats_sessions_as_signed_out(pg_dsn):
    async def scenario():
        async with Harness(PostgresStorage(pg_dsn, SECRET), None) as a:
            emma = await a.sign_in("emma.lee")
        async with Harness(PostgresStorage(pg_dsn, "another-secret-" + "y" * 32), None) as b:
            return (await b.client.get("/api/auth/me", headers=emma)).status_code

    assert run(scenario()) == 401
