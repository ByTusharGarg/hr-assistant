"""HR policy handbook: split into sections and searched for the agent's search_handbook tool.

This first version ranks sections by keyword overlap in memory, which is enough for a
handbook of a few dozen sections and needs no database. The Retriever interface is
what a pgvector (embedding) retriever will implement later.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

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
    def search(self, query: str, k: int = 3) -> list[Chunk]: ...
    def get(self, chunk_id: str) -> Chunk | None: ...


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
