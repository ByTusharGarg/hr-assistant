"""HR policy handbook: split into sections and searched for the agent's search_handbook tool.

Supports two Retriever implementations:
- KeywordRetriever: in-memory TF-IDF scoring (used when DATABASE_URL is unset, in offline
  tests, or as a fallback before an embedding key is configured).
- PgVectorRetriever: stores section embeddings in Postgres (`hr_handbook_chunks`) using
  pgvector and ranks sections by cosine similarity (`<=>`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .embeddings import Embedder

log = logging.getLogger(__name__)

STOPWORDS = set(
    "a an and are as at be by can do does for from has have how i if in is it its my of on "
    "or our the their this to was we what when which who will with you your".split()
)


@dataclass(frozen=True)
class Chunk:
    id: str        # stable id the model cites, e.g. "leave-carry-forward"
    section: str   # human-readable heading path, e.g. "Leave > Carry forward"
    text: str


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    out = []
    for w in words:
        if w in STOPWORDS or len(w) < 2:
            continue
        # crude stemming so "leaves"/"leave", "approved"/"approve" match
        for suffix in ("ing", "ed", "es", "s"):
            if w.endswith(suffix) and len(w) - len(suffix) >= 4:
                w = w[: -len(suffix)]
                break
        out.append(w)
    return out


def chunk_markdown(markdown: str) -> list[Chunk]:
    """One chunk per '###' subsection (or '##' section without subsections)."""
    chunks: list[Chunk] = []
    h2 = h3 = ""
    lines: list[str] = []

    def flush() -> None:
        body = "\n".join(lines).strip()
        if body and h2:
            section = f"{h2} > {h3}" if h3 else h2
            chunks.append(Chunk(_slug(section), section, body))
        lines.clear()

    for line in markdown.splitlines():
        if line.startswith("## "):
            flush()
            h2, h3 = line[3:].strip(), ""
        elif line.startswith("### "):
            flush()
            h3 = line[4:].strip()
        elif not line.startswith("# "):
            lines.append(line)
    flush()
    return chunks


class Retriever(Protocol):
    def search(self, query: str, k: int = 3) -> list[Chunk] | Awaitable[list[Chunk]]: ...
    def get(self, chunk_id: str) -> Chunk | None | Awaitable[Chunk | None]: ...


class KeywordRetriever:
    """TF-IDF-style scoring over section heading + text."""

    def __init__(self, chunks: list[Chunk]):
        self.chunks = chunks
        self.docs = [Counter(_terms(c.section + " " + c.section + " " + c.text)) for c in chunks]
        df = Counter(t for d in self.docs for t in d)
        n = len(chunks)
        self.idf = {t: math.log(1 + n / f) for t, f in df.items()}

    def get(self, chunk_id: str) -> Chunk | None:
        """The section a citation like [leave-carry-forward] points to."""
        return next((c for c in self.chunks if c.id == chunk_id), None)

    @classmethod
    def from_file(cls, path: Path) -> "KeywordRetriever":
        return cls(chunk_markdown(path.read_text(encoding="utf-8")))

    def search(self, query: str, k: int = 3) -> list[Chunk]:
        q = set(_terms(query))
        scored = []
        for chunk, doc in zip(self.chunks, self.docs):
            score = sum(self.idf.get(t, 0) * (1 + math.log(doc[t])) for t in q if doc[t])
            if score > 0:
                scored.append((score, chunk))
        scored.sort(key=lambda x: -x[0])
        return [c for _, c in scored[:k]]


def _embed_text(chunk: Chunk) -> str:
    return f"{chunk.section}\n\n{chunk.text}"


def _chunk_hash(chunk: Chunk) -> str:
    return hashlib.sha256(_embed_text(chunk).encode("utf-8")).hexdigest()


def _vector_literal(vec: list[float]) -> str:
    if not vec:
        raise ValueError("Embedding vector must not be empty.")
    for x in vec:
        if not math.isfinite(x):
            raise ValueError("Embedding vector contains non-finite values.")
    return "[" + ",".join(f"{x:.8f}" for x in vec) + "]"


def _row_to_chunk(row: Any) -> Chunk:
    if isinstance(row, dict):
        return Chunk(row["id"], row["section"], row["text"])
    return Chunk(row[0], row[1], row[2])


def _row_meta(row: Any) -> tuple[str, str, str]:
    if isinstance(row, dict):
        return row["id"], row["content_hash"], row["embed_model"]
    return row[0], row[1], row[2]


class PgVectorRetriever:
    """Semantic handbook search backed by Postgres pgvector."""

    def __init__(
        self,
        pool: Any,
        chunks: list[Chunk],
        embedder: Embedder | Callable[[], Embedder | None],
        *,
        fallback: KeywordRetriever | None = None,
        strict: bool = False,
    ):
        self.pool = pool
        self.chunks = chunks
        self._by_id = {c.id: c for c in chunks}
        self._embedder_source = embedder
        self.fallback = fallback
        self.strict = strict
        self._vector_type = "vector"
        self._distance_op = "<=>"
        self._pgvector_ready = False
        self._sync_lock = asyncio.Lock()
        self._synced_key: tuple[str, str] | None = None
        self._handbook_hash = hashlib.sha256(
            "|".join(f"{c.id}:{_chunk_hash(c)}" for c in chunks).encode("utf-8")
        ).hexdigest()

    @classmethod
    def from_file(
        cls,
        pool: Any,
        path: Path,
        embedder: Embedder | Callable[[], Embedder | None],
        *,
        fallback: KeywordRetriever | None = None,
        strict: bool = False,
    ) -> "PgVectorRetriever":
        chunks = chunk_markdown(path.read_text(encoding="utf-8"))
        if fallback is None and not strict:
            fallback = KeywordRetriever(chunks)
        return cls(pool, chunks, embedder, fallback=fallback, strict=strict)

    def _current_embedder(self) -> Embedder | None:
        if callable(self._embedder_source):
            return self._embedder_source()
        return self._embedder_source

    async def _resolve_vector_type(self, conn: Any) -> str | None:
        for candidate in ("vector", "public.vector"):
            cur = await conn.execute("SELECT to_regtype(%s) AS t", (candidate,))
            row = await cur.fetchone()
            val = row["t"] if isinstance(row, dict) else (row[0] if row else None)
            if val is not None:
                return candidate
        return None

    async def setup(self) -> None:
        """Ensure the pgvector extension and chunks table exist, then sync embeddings if ready."""
        try:
            async with self.pool.connection() as conn:
                vtype = await self._resolve_vector_type(conn)
                if vtype is None:
                    await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
                    vtype = await self._resolve_vector_type(conn)
                if vtype is None:
                    raise RuntimeError("pgvector type 'vector' is not available after CREATE EXTENSION.")
                self._vector_type = vtype
                self._distance_op = "OPERATOR(public.<=>)" if vtype == "public.vector" else "<=>"
                await conn.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS hr_handbook_chunks (
                        id           text PRIMARY KEY,
                        section      text NOT NULL,
                        text         text NOT NULL,
                        content_hash text NOT NULL,
                        embed_model  text NOT NULL,
                        embedding    {self._vector_type} NOT NULL,
                        updated_at   timestamptz NOT NULL DEFAULT now()
                    )
                    """
                )
            self._pgvector_ready = True
        except Exception as e:
            self._pgvector_ready = False
            if self.strict:
                raise RuntimeError(f"Could not set up pgvector handbook table: {e}") from e
            log.warning("pgvector setup unavailable (%s); falling back to keyword handbook search", e)
            return

        embedder = self._current_embedder()
        if embedder is None:
            if self.strict:
                raise RuntimeError(
                    "RAG_MODE=pgvector requires an embedding provider "
                    "(configure OpenAI, Gemini, Mistral, OpenRouter, or Ollama)."
                )
            log.info("No embedding provider configured yet; using keyword fallback until one is added")
            return
        try:
            await self.sync(embedder)
        except Exception as e:
            if self.strict:
                raise
            log.warning("Initial pgvector handbook sync failed (%s); will retry or fall back", e)

    async def sync(self, embedder: Embedder) -> int:
        """Index new or changed handbook sections; returns the number of chunks embedded."""
        async with self._sync_lock:
            target_hashes = {c.id: _chunk_hash(c) for c in self.chunks}
            async with self.pool.connection() as conn:
                cur = await conn.execute("SELECT id, content_hash, embed_model FROM hr_handbook_chunks")
                rows = await cur.fetchall()
                existing = {cid: (chash, model) for cid, chash, model in (_row_meta(r) for r in rows)}

                stale_ids = [cid for cid in existing if cid not in target_hashes]
                if stale_ids:
                    await conn.execute("DELETE FROM hr_handbook_chunks WHERE id = ANY(%s)", (stale_ids,))

                dirty = [
                    c for c in self.chunks
                    if existing.get(c.id) != (target_hashes[c.id], embedder.model_id)
                ]
                if dirty:
                    vectors = await embedder.embed([_embed_text(c) for c in dirty])
                    if len(vectors) != len(dirty):
                        raise RuntimeError(f"Expected {len(dirty)} embeddings, got {len(vectors)}.")
                    sql = (
                        f"INSERT INTO hr_handbook_chunks (id, section, text, content_hash, embed_model, embedding) "
                        f"VALUES (%s, %s, %s, %s, %s, %s::{self._vector_type}) "
                        f"ON CONFLICT (id) DO UPDATE SET "
                        f"section = EXCLUDED.section, text = EXCLUDED.text, "
                        f"content_hash = EXCLUDED.content_hash, embed_model = EXCLUDED.embed_model, "
                        f"embedding = EXCLUDED.embedding, updated_at = now()"
                    )
                    for chunk, vec in zip(dirty, vectors):
                        await conn.execute(
                            sql,
                            (
                                chunk.id,
                                chunk.section,
                                chunk.text,
                                target_hashes[chunk.id],
                                embedder.model_id,
                                _vector_literal(vec),
                            ),
                        )
            self._synced_key = (embedder.model_id, self._handbook_hash)
            return len(dirty)

    async def search(self, query: str, k: int = 3) -> list[Chunk]:
        if not query.strip() or k <= 0:
            return []
        if not self._pgvector_ready:
            if self.fallback is not None and not self.strict:
                return self.fallback.search(query, k)
            raise RuntimeError("pgvector retriever is not initialized.")

        embedder = self._current_embedder()
        if embedder is None:
            if self.fallback is not None and not self.strict:
                return self.fallback.search(query, k)
            raise RuntimeError("No embedding provider configured for pgvector search.")

        try:
            if self._synced_key != (embedder.model_id, self._handbook_hash):
                await self.sync(embedder)
            query_vec = (await embedder.embed([query]))[0]
            sql = (
                f"SELECT id, section, text FROM hr_handbook_chunks "
                f"WHERE embed_model = %s "
                f"ORDER BY embedding {self._distance_op} %s::{self._vector_type} "
                f"LIMIT %s"
            )
            async with self.pool.connection() as conn:
                cur = await conn.execute(sql, (embedder.model_id, _vector_literal(query_vec), k))
                rows = await cur.fetchall()
            return [_row_to_chunk(r) for r in rows]
        except Exception as e:
            if self.fallback is not None and not self.strict:
                log.warning("pgvector search failed (%s); falling back to keyword search", e)
                return self.fallback.search(query, k)
            raise

    async def get(self, chunk_id: str) -> Chunk | None:
        if self._pgvector_ready:
            async with self.pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT id, section, text FROM hr_handbook_chunks WHERE id = %s",
                    (chunk_id,),
                )
                row = await cur.fetchone()
            if row is not None:
                return _row_to_chunk(row)
        return self._by_id.get(chunk_id)
