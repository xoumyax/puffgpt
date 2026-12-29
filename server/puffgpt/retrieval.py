"""Finds the passages that matter, in files and in web pages.

Two rankings are merged: exact words (SQLite FTS5) and meaning (a small local model).
If the model cannot be loaded, exact words alone still work.
"""

from __future__ import annotations

import gc
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass

import numpy as np

from .files import count_tokens
from .store import Store

log = logging.getLogger(__name__)

MODEL = "BAAI/bge-small-en-v1.5"
IDLE_SECONDS = 600
MOST_EMBEDDED = 1000  # passages per file, about 40 seconds; the rest are found by their words only
RANK_CONSTANT = 60
_HEADING = re.compile(r"^(?=#{1,6} )", re.M)
_UNIT = re.compile(r".+?(?:[.!?][\"')\]]*\s+|\n+|\Z)", re.S)
_COMMON = frozenset(
    "a about an and are as at be by can did do does for from had has have how i in is it its me my of on or say says "
    "tell that the their there this to was we were what when where which who why will with you your".split())


@dataclass
class Passage:
    file_id: str
    name: str
    seq: int
    text: str


def _units(text: str, most: int) -> list[str]:
    """Sentences and lines, each with the space that follows it, none longer than `most` characters."""
    out = []
    for unit in _UNIT.findall(text):
        while len(unit) > most:
            cut = unit.rfind(" ", most // 2, most) + 1 or most
            out.append(unit[:cut])
            unit = unit[cut:]
        out.append(unit)
    return out


def split(text: str, size: int = 500, overlap: int = 60) -> list[str]:
    most, shared = size * 4, overlap * 4
    sections: list[str] = []
    for section in _HEADING.split(text):
        if not section.strip():
            continue
        if sections and re.fullmatch(r"(?:#{1,6} [^\n]*\s*)+", sections[-1]):
            sections[-1] += section  # a heading with nothing under it belongs to what follows
        else:
            sections.append(section)

    parts = []
    for section in sections:
        held: list[str] = []
        for unit in _units(section, most):
            if sum(map(len, held)) + len(unit) > most:
                # end at the last paragraph if that still fills half the passage
                cut, filled = len(held), 0
                for n, u in enumerate(held, 1):
                    filled += len(u)
                    if filled >= most // 2 and u.endswith("\n\n"):
                        cut = n
                parts.append("".join(held[:cut]))
                rest = held[cut:]
                room = min(shared, most - len(unit) - sum(map(len, rest)))
                tail: list[str] = []
                for u in reversed(held[:cut]):
                    room -= len(u)
                    if room < 0:
                        break
                    tail.insert(0, u)
                held = tail + rest
            held.append(unit)
        parts.append("".join(held))
    return [p.strip() for p in parts if p.strip()]


class Embedder:
    def __init__(self) -> None:
        self._model = None
        self._used = 0.0
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding
                from huggingface_hub.constants import HF_HUB_CACHE

                self._model = TextEmbedding(MODEL, cache_dir=HF_HUB_CACHE, threads=4)
            try:
                return np.array(list(self._model.embed(texts, batch_size=16)), dtype=np.float32)
            finally:
                self._used = time.monotonic()

    def unload_if_idle(self, now: float) -> None:
        if now - self._used >= IDLE_SECONDS:
            self.unload()

    def unload(self) -> None:
        with self._lock:
            if self._model is not None:
                self._model = None
                gc.collect()


def _match(query: str) -> str:
    """The query as quoted words, so nothing in it can act as an FTS5 operator."""
    words = [w for w in re.findall(r"\w+(?:[-./]\w+)*", query.lower()) if w not in _COMMON]
    return " OR ".join(f'"{w}"' for w in dict.fromkeys(words[:40]))


def _merge(by_words: Sequence[int], by_meaning: Sequence[int], words_only: Collection[int] = ()) -> list[int]:
    """`words_only` items were never ranked by meaning, so their place by words stands in for both."""
    scores: dict[int, float] = {}
    for place, item in enumerate(by_words, 1):
        scores[item] = (2 if item in words_only else 1) / (RANK_CONSTANT + place)
    for place, item in enumerate(by_meaning, 1):
        scores[item] = scores.get(item, 0.0) + 1 / (RANK_CONSTANT + place)
    return sorted(scores, key=scores.__getitem__, reverse=True)


class Retrieval:
    def __init__(self, store: Store, embedder: Embedder) -> None:
        self._store = store
        self._embedder = embedder
        self._indexing = threading.Lock()

    def _embed(self, texts: Sequence[str]) -> np.ndarray | None:
        try:
            return self._embedder.embed(texts)
        except Exception as error:  # any failure here only means a plainer search
            log.warning("The passage model is not available: %s", type(error).__name__)
            return None

    def index(self, file_id: str) -> None:
        rows = self._store.rows("select text from file where id=?", (file_id,))
        texts = split(rows[0]["text"]) if rows else []
        vectors = self._embed(texts[:MOST_EMBEDDED]) if texts else None
        with self._store.write() as c:
            c.execute("delete from passage where file_id=?", (file_id,))
            if c.execute("select 1 from file where id=?", (file_id,)).fetchone():
                c.executemany(
                    "insert into passage(file_id, seq, text, embedding) values(?,?,?,?)",
                    [(file_id, n, t, vectors[n].tobytes() if vectors is not None and n < len(vectors) else None)
                     for n, t in enumerate(texts)])

    def _prepare(self, file_ids: Sequence[str]) -> None:
        with self._indexing:
            marks = ",".join("?" * len(file_ids))
            done = {r[0] for r in self._store.rows(
                f"select file_id from passage where file_id in ({marks}) "
                "group by file_id having count(embedding) > 0", file_ids)}
            for file_id in file_ids:
                if file_id not in done:
                    self.index(file_id)

    def best(self, query: str, file_ids: Sequence[str], k: int = 12) -> list[Passage]:
        if not file_ids:
            return []
        self._prepare(file_ids)
        marks, words, by_words = ",".join("?" * len(file_ids)), _match(query), []
        if words:
            by_words = [r[0] for r in self._store.rows(
                "select p.id from passage_fts f join passage p on p.id = f.rowid "
                f"where passage_fts match ? and p.file_id in ({marks}) order by f.rank limit 200",
                (words, *file_ids))]
        by_meaning: list[int] = []
        rows = self._store.rows(
            f"select id, embedding from passage where file_id in ({marks}) and embedding is not null", file_ids)
        asked = self._embed([query]) if rows and query.strip() else None
        if asked is not None:
            vectors = np.frombuffer(b"".join(r["embedding"] for r in rows), dtype=np.float32).reshape(len(rows), -1)
            by_meaning = [rows[n]["id"] for n in np.argsort(-(vectors @ asked[0]), kind="stable")]
        chosen = _merge(by_words, by_meaning, set(by_words) - set(by_meaning))[:k]
        found = {r["id"]: Passage(r["file_id"], r["name"], r["seq"], r["text"]) for r in self._store.rows(
            "select p.id, p.file_id, f.name, p.seq, p.text from passage p join file f on f.id = p.file_id "
            f"where p.id in ({','.join('?' * len(chosen))})", chosen)}
        return [found[id] for id in chosen if id in found]

    def rank(self, query: str, texts: Sequence[str], budget: int) -> list[int]:
        """Which texts to keep, best first, within a number of tokens."""
        if not texts:
            return []
        by_words, words = [], _match(query)
        if words:
            db = sqlite3.connect(":memory:")
            db.execute("create virtual table t using fts5(text, tokenize='porter unicode61')")
            db.executemany("insert into t(rowid, text) values(?,?)", enumerate(texts))
            by_words = [r[0] for r in db.execute("select rowid from t where t match ? order by rank", (words,))]
            db.close()
        vectors = self._embed([query, *texts]) if query.strip() else None
        by_meaning = [] if vectors is None else np.argsort(-(vectors[1:] @ vectors[0]), kind="stable").tolist()
        kept = []
        for n in _merge(by_words, by_meaning) or range(len(texts)):
            size = count_tokens(texts[n])
            if size <= budget:
                budget -= size
                kept.append(n)
        return kept
