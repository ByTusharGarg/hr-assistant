"""Offline and Postgres tests for pgvector handbook RAG and embedding providers."""

from __future__ import annotations

import json
import math
import os
import re
from contextlib import asynccontextmanager

import httpx
import pytest

from hr_assistant.agent import Agent
from hr_assistant.config import BACKEND_DIR, Settings
from hr_assistant.embeddings import (
    GeminiEmbedder,
    OllamaEmbedder,
    OpenAIEmbedder,
    resolve_embedder,
)
from hr_assistant.handbook import Chunk, PgVectorRetriever, chunk_markdown
from hr_assistant.models import SettingsStore
from hr_assistant.tools import ToolBox

from test_agent import FakeMCP, FakeModel, collect, text, tool_use

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def no_env_keys(monkeypatch):
    for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def _cosine_distance(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 1.0
    return 1.0 - dot / (na * nb)


def _parse_vec(s: str) -> list[float]:
    return [float(x) for x in s.strip("[]").split(",") if x]


class FakeCursor:
    def __init__(self, rows):
        self._rows = list(rows)

    async def fetchone(self):
        return self._rows[0] if self._rows else None

    async def fetchall(self):
        return list(self._rows)


class FakeConn:
    """In-memory stand-in for an async psycopg connection supporting pgvector queries."""

    def __init__(self, db: dict, *, vector_installed: bool = True):
        self.db = db
        self.vector_installed = vector_installed

    async def execute(self, sql: str, params=None):
        q = " ".join(sql.split())
        if q.startswith("SELECT to_regtype"):
            name = params[0]
            has = self.db["extension"] and name in ("vector", "public.vector")
            return FakeCursor([{"t": name if has else None}])
        if q.startswith("CREATE EXTENSION"):
            if not self.vector_installed:
                raise RuntimeError('extension "vector" is not available')
            self.db["extension"] = True
            return FakeCursor([])
        if q.startswith("CREATE TABLE"):
            self.db["table"] = True
            return FakeCursor([])
        if q.startswith("SELECT id, content_hash, embed_model FROM hr_handbook_chunks"):
            return FakeCursor([
                {"id": cid, "content_hash": r["content_hash"], "embed_model": r["embed_model"]}
                for cid, r in self.db["rows"].items()
            ])
        if q.startswith("DELETE FROM hr_handbook_chunks WHERE id = ANY"):
            for cid in params[0]:
                self.db["rows"].pop(cid, None)
            return FakeCursor([])
        if q.startswith("INSERT INTO hr_handbook_chunks"):
            cid, section, body, chash, model, vec_str = params
            self.db["rows"][cid] = {
                "id": cid,
                "section": section,
                "text": body,
                "content_hash": chash,
                "embed_model": model,
                "embedding": _parse_vec(vec_str),
            }
            return FakeCursor([])
        if "ORDER BY embedding <=>" in q:
            model, vec_str, limit = params
            q_vec = _parse_vec(vec_str)
            candidates = [r for r in self.db["rows"].values() if r["embed_model"] == model]
            candidates.sort(key=lambda r: _cosine_distance(r["embedding"], q_vec))
            return FakeCursor([
                {"id": r["id"], "section": r["section"], "text": r["text"]}
                for r in candidates[:limit]
            ])
        if q.startswith("SELECT id, section, text FROM hr_handbook_chunks WHERE id ="):
            r = self.db["rows"].get(params[0])
            return FakeCursor([{"id": r["id"], "section": r["section"], "text": r["text"]}] if r else [])
        raise AssertionError(f"Unexpected SQL in FakeConn: {q}")


class FakePool:
    def __init__(self, *, vector_installed: bool = True):
        self.db = {"extension": vector_installed, "table": False, "rows": {}}
        self.vector_installed = vector_installed

    @asynccontextmanager
    async def connection(self):
        yield FakeConn(self.db, vector_installed=self.vector_installed)


class FakeEmbedder:
    """Deterministic keyword-projection embedder for offline semantic search tests."""

    def __init__(self, model_id: str = "fake:embed-v1"):
        self.model_id = model_id
        self.calls: list[list[str]] = []

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vocab = ("carry", "forward", "sick", "medical", "certificate", "notice", "period", "holiday", "clock")
        out = []
        for t in texts:
            words = set(re.findall(r"[a-z]+", t.lower()))
            vec = [1.0 if w in words else 0.01 for w in vocab]
            out.append(vec)
        return out


# ---- embedder HTTP clients ---------------------------------------------------


async def test_openai_embedder_sorts_by_index_and_sends_dimensions():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        assert req.headers["authorization"] == "Bearer sk-test"
        return httpx.Response(200, json={
            "data": [
                {"index": 1, "embedding": [0.3, 0.4]},
                {"index": 0, "embedding": [0.1, 0.2]},
            ]
        })

    emb = OpenAIEmbedder("sk-test", "text-embedding-3-small", dimensions=2, transport=httpx.MockTransport(handler))
    vecs = await emb.embed(["first", "second"])
    assert vecs == [[0.1, 0.2], [0.3, 0.4]]
    assert seen == [{"model": "text-embedding-3-small", "input": ["first", "second"], "dimensions": 2}]


async def test_gemini_and_ollama_embedders():
    def gemini_handler(req):
        assert req.headers["x-goog-api-key"] == "gem-key"
        body = json.loads(req.content)
        assert body["requests"][0]["outputDimensionality"] == 3
        return httpx.Response(200, json={"embeddings": [{"values": [0.5, 0.6, 0.7]}]})

    gem = GeminiEmbedder("gem-key", "gemini-embedding-001", dimensions=3, transport=httpx.MockTransport(gemini_handler))
    assert await gem.embed(["hello"]) == [[0.5, 0.6, 0.7]]

    def ollama_handler(req):
        assert str(req.url) == "http://127.0.0.1:11434/api/embed"
        return httpx.Response(200, json={"embeddings": [[0.9, 0.1]]})

    oll = OllamaEmbedder("nomic-embed-text", transport=httpx.MockTransport(ollama_handler))
    assert await oll.embed(["hello"]) == [[0.9, 0.1]]


def test_resolve_embedder_picks_from_settings_or_env(tmp_path, monkeypatch):
    store = SettingsStore(tmp_path / "settings.json")
    assert resolve_embedder(store, Settings()) is None

    monkeypatch.setenv("GEMINI_API_KEY", "gem-env")
    emb = resolve_embedder(store, Settings())
    assert emb is not None and emb.model_id == "gemini:gemini-embedding-001"

    store.update({
        "providers": {"openai": {"api_key": "sk-o"}},
        "models": [{"id": "gpt", "label": "GPT", "provider": "openai", "model": "gpt-5"}],
    })
    emb2 = resolve_embedder(store, Settings())
    assert emb2 is not None and emb2.model_id == "openai:text-embedding-3-small"

    s = Settings()
    s.embedding_provider = "ollama"
    s.embedding_model = "mxbai-embed-large"
    emb3 = resolve_embedder(store, s)
    assert emb3 is not None and emb3.model_id == "ollama:mxbai-embed-large"


# ---- PgVectorRetriever -------------------------------------------------------


async def test_pgvector_retriever_syncs_incrementally_and_searches():
    chunks = chunk_markdown((BACKEND_DIR / "data" / "handbook.md").read_text(encoding="utf-8"))
    pool = FakePool()
    emb = FakeEmbedder()
    r = PgVectorRetriever(pool, chunks, emb)
    await r.setup()

    assert len(pool.db["rows"]) == len(chunks)
    assert len(emb.calls) == 1 and len(emb.calls[0]) == len(chunks)

    # Re-syncing unchanged chunks makes zero embedding calls.
    assert await r.sync(emb) == 0
    assert len(emb.calls) == 1

    hits = await r.search("can I carry forward unused leave?", k=2)
    assert hits[0].id == "leave-carry-forward"
    assert (await r.get("leave-sick-leave")).section == "Leave > Sick leave"

    # Modifying one chunk and dropping another updates only the diff.
    edited = [Chunk(c.id, c.section, c.text + " Updated.") if c.id == "leave-carry-forward" else c for c in chunks[:-1]]
    r2 = PgVectorRetriever(pool, edited, emb)
    await r2.setup()
    assert len(pool.db["rows"]) == len(edited)
    updated_cf = next(c for c in edited if c.id == "leave-carry-forward")
    assert emb.calls[-1] == [f"Leave > Carry forward\n\n{updated_cf.text}"]

    # Switching embedding model re-embeds all chunks under the new model_id.
    emb_v2 = FakeEmbedder("fake:embed-v2")
    r3 = PgVectorRetriever(pool, edited, emb_v2)
    await r3.setup()
    assert len(emb_v2.calls[0]) == len(edited)


async def test_pgvector_retriever_falls_back_then_upgrades_when_key_added(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    pool = FakePool()
    fake = FakeEmbedder()
    r = PgVectorRetriever.from_file(
        pool,
        BACKEND_DIR / "data" / "handbook.md",
        lambda: fake if store.is_configured("openai") else None,
    )
    await r.setup()
    assert pool.db["rows"] == {}  # no key yet

    # Fallback keyword search works before any key is saved.
    hits = await r.search("medical certificate for sick leave")
    assert hits[0].id == "leave-sick-leave"
    assert fake.calls == []

    # Once admin saves an API key, the next search lazily indexes and uses pgvector.
    store.update({
        "providers": {"openai": {"api_key": "sk-o"}},
        "models": [{"id": "gpt", "label": "GPT", "provider": "openai", "model": "gpt-5"}],
    })
    hits2 = await r.search("carry forward unused leave")
    assert hits2[0].id == "leave-carry-forward"
    assert len(pool.db["rows"]) > 0 and len(fake.calls) == 2


async def test_pgvector_strict_mode_errors_when_extension_missing():
    pool = FakePool(vector_installed=False)
    r = PgVectorRetriever.from_file(pool, BACKEND_DIR / "data" / "handbook.md", FakeEmbedder(), strict=True)
    with pytest.raises(RuntimeError, match="pgvector"):
        await r.setup()


async def test_agent_uses_async_pgvector_retriever():
    pool = FakePool()
    r = PgVectorRetriever.from_file(pool, BACKEND_DIR / "data" / "handbook.md", FakeEmbedder())
    await r.setup()
    toolbox = await ToolBox(FakeMCP(), r).load()
    model = FakeModel(
        [tool_use("t1", "search_handbook", {"query": "medical certificate sick leave"})],
        [text("2+ days need a medical certificate [leave-sick-leave].")],
    )
    agent = Agent(model, toolbox, Settings())
    events = await collect(agent.chat("pg1", "Do I need a medical certificate?"))
    assert events[-1]["type"] == "done"
    tool_result = model.seen[1][-1]["content"][0]["content"]
    assert "leave-sick-leave" in tool_result


# ---- real Postgres + pgvector integration test -------------------------------

TEST_DB = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.skipif(not TEST_DB, reason="set TEST_DATABASE_URL to run Postgres pgvector tests")
async def test_pgvector_against_real_postgres():
    import psycopg
    from psycopg_pool import AsyncConnectionPool
    from psycopg.rows import dict_row

    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        has_ext = conn.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'").fetchone()
        if not has_ext:
            pytest.skip("pgvector extension is not installed on TEST_DATABASE_URL")
        conn.execute("DROP SCHEMA IF EXISTS hr_assistant_rag_test CASCADE")
        conn.execute("CREATE SCHEMA hr_assistant_rag_test")
        if conn.execute("SELECT to_regtype('public.vector')").fetchone()[0] is None:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")

    sep = "&" if "?" in TEST_DB else "?"
    dsn = f"{TEST_DB}{sep}options=-csearch_path%3Dhr_assistant_rag_test"
    pool = AsyncConnectionPool(
        dsn, min_size=1, max_size=2, open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=15)
    try:
        r = PgVectorRetriever.from_file(pool, BACKEND_DIR / "data" / "handbook.md", FakeEmbedder(), strict=True)
        await r.setup()
        hits = await r.search("carry forward unused leave", k=2)
        assert hits[0].id == "leave-carry-forward"
        assert (await r.get("leave-carry-forward")) is not None
    finally:
        await pool.close()
