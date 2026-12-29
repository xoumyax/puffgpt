"""Takes in PDF, TXT and MD files, keeps them by hash, and turns them into text."""

from __future__ import annotations

import asyncio
import codecs
import hashlib
import json
import logging
import os
import re
import signal
import sqlite3
import time
import uuid
from collections.abc import Sequence
from pathlib import Path

from .config import scrub
from .store import Store, VaultMissing

log = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024
PART_PAGES = 100
PART_SECONDS = 300
FEWEST_LETTERS = 20
PLAIN = "Read as plain text"
WRONG_TYPE = "Choose a PDF, TXT or MD file."

# All the reader is told about this Mac: where to find its models, and nothing secret
_PASSED_ON = ("HOME", "PATH", "TMPDIR", "HF_HOME", "HF_HUB_CACHE", "XDG_CACHE_HOME")
_UNPRINTABLE = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")


def whole(text: str) -> str:
    """Joins characters that arrived in two halves, and replaces halves that are alone: neither can be stored."""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def tidy(text: str) -> str:
    """Pasted text with one kind of line end and nothing invisible that cannot be stored or sent."""
    return _UNPRINTABLE.sub("", re.sub(r"\r\n|[\r\x0b\x0c]", "\n", whole(text)))


class BadFile(Exception):
    """str() is the message to show."""


class Unreadable(Exception):
    pass


UNREADABLE = {
    "empty": "{name} has no text in it. It may be a scan.",
    "password": "{name} is password protected. Remove the password and add it again.",
    "damaged": "{name} could not be read. It may be damaged.",
}


def count_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def _decode(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        tries = ("utf-16",)
    else:
        tries = ("utf-8-sig", "cp1252")
    for encoding in tries:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if not _UNPRINTABLE.search(text):
            return text
    raise BadFile(WRONG_TYPE)


class Parser:
    """Runs the reader in its own process, one file at a time, in arrival order."""

    def __init__(self, command: Sequence[str], limit: float = PART_SECONDS) -> None:
        self._command = list(command)
        self._limit = limit
        self._turn = asyncio.Lock()
        self._process: asyncio.subprocess.Process | None = None
        self._mode = ""

    @classmethod
    def default(cls, repo: Path) -> Parser:
        folder = repo / "parser"
        return cls([str(folder / ".venv/bin/python"), "-I", str(folder / "worker.py")])

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process else None

    def kill(self) -> None:
        """Stop a heavy read. The file is then read again as plain text, which needs little memory."""
        if self._mode == "docling":
            self._end()

    def _end(self) -> None:
        if self._process and self._process.returncode is None:
            try:
                os.killpg(self._process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    async def _run(self, mode: str, *args: object) -> bytes | None:
        """What the worker printed, or None if it failed or took too long."""
        environment = {k: os.environ[k] for k in _PASSED_ON if k in os.environ}
        self._process = await asyncio.create_subprocess_exec(
            *self._command, mode, *map(str, args),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={**environment, "HF_HUB_OFFLINE": "1", "OMP_NUM_THREADS": "4"}, start_new_session=True)
        self._mode = mode
        try:
            async with asyncio.timeout(self._limit):
                printed, complaint = await self._process.communicate()
            if self._process.returncode == 0:
                return printed
            last = complaint.decode("utf-8", "replace").strip().rpartition("\n")[2]
            log.warning("PDF reader (%s) ended with %s: %s", mode, self._process.returncode, scrub(last)[:300])
            return None
        except TimeoutError:
            log.warning("PDF reader (%s) took more than %s seconds", mode, self._limit)
            return None
        finally:
            self._end()
            await self._process.wait()
            self._process, self._mode = None, ""

    async def _pages(self, mode: str, path: Path, first: int, last: int) -> str | None:
        out = path.with_name(path.name + ".part")
        try:
            if await self._run(mode, path, out, first, last) is None:
                return None
            return out.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        finally:
            out.unlink(missing_ok=True)

    async def plain(self, path: Path, pages: int) -> str | None:
        return await self._pages("plain", path, 1, pages)

    async def _docling(self, path: Path, pages: int) -> str | None:
        parts = []
        for first in range(1, pages + 1, PART_PAGES):
            part = await self._pages("docling", path, first, min(first + PART_PAGES - 1, pages))
            if part is None:
                return None
            parts.append(part.strip())
        return "\n\n".join(parts)

    async def read(self, path: Path) -> tuple[str, str]:
        async with self._turn:
            printed = await self._run("info", path)
            found = json.loads(printed) if printed else {"error": "damaged"}
            if "error" in found:
                raise Unreadable(found["error"])
            text, note = await self._docling(path, found["pages"]), ""
            if text is None:
                text, note = await self.plain(path, found["pages"]), PLAIN
            if text is None:
                raise Unreadable("damaged")
        text = text.replace("\x00", "")
        if sum(c.isalpha() for c in text) < FEWEST_LETTERS:
            raise Unreadable("empty")
        return text, note


class Files:
    def __init__(self, store: Store, parser: Parser) -> None:
        self.parser = parser
        self._store = store
        self._reading: dict[str, asyncio.Task] = {}

    def _path(self, sha: str) -> Path:
        return self._store.data / "files" / sha

    async def add(
        self, user_id: str, name: str, data: bytes, *, chat_id: str | None = None, project_id: str | None = None,
    ) -> str:
        name = re.sub(r"[\x00-\x1f\x7f]+", " ", name).strip()
        kind = Path(name).suffix.lower().lstrip(".")
        if kind not in ("pdf", "txt", "md"):
            raise BadFile(WRONG_TYPE)
        if len(data) >= MAX_BYTES:
            raise BadFile(f"{name} is too large. Choose a file under 10 MB.")
        looks_pdf = b"%PDF-" in data[:1024]
        if looks_pdf != (kind == "pdf"):
            raise BadFile(WRONG_TYPE)
        text = "" if looks_pdf else _decode(data)
        if not looks_pdf and not text.strip():
            raise BadFile(f"{name} has no text in it.")

        return self._add(user_id, name, kind, data, text, chat_id, project_id)

    def add_text(self, user_id: str, name: str, text: str, *, chat_id: str) -> str:
        """Text that was pasted, not chosen as a file, so there is no type to check."""
        data = text.encode()
        if len(data) >= MAX_BYTES:
            raise BadFile("That text is too long. Paste less than 10 MB.")
        return self._add(user_id, name, "txt", data, text, chat_id, None)

    def _add(
        self, user_id: str, name: str, kind: str, data: bytes, text: str, chat_id: str | None, project_id: str | None,
    ) -> str:
        if not self._store.available():
            raise VaultMissing
        looks_pdf = kind == "pdf"
        id, sha = uuid.uuid4().hex, hashlib.sha256(data).hexdigest()
        with self._store.write() as c:
            c.execute(
                "insert into file(id, user_id, chat_id, project_id, name, sha256, bytes, kind, tokens, status, text, "
                "created) values(?,?,?,?,?,?,?,?,?,?,?,?)",
                (id, user_id, chat_id, project_id, name, sha, len(data), kind, count_tokens(text),
                 "reading" if looks_pdf else "ready", text, time.time()))
            self._keep(sha, data)
        if looks_pdf:
            self._start(id, name, sha)
        return id

    def _keep(self, sha: str, data: bytes) -> None:
        path = self._path(sha)
        if not path.exists():
            draft = path.with_name(sha + ".new")
            draft.write_bytes(data)
            os.replace(draft, path)

    def _start(self, id: str, name: str, sha: str) -> None:
        task = asyncio.create_task(self._read(id, name, sha))
        self._reading[id] = task
        task.add_done_callback(lambda _: self._reading.pop(id, None))

    async def _read(self, id: str, name: str, sha: str) -> None:
        try:
            try:
                text, note = await self.parser.read(self._path(sha))
                status = "ready"
            except Unreadable as error:
                text, note, status = "", UNREADABLE[str(error)].format(name=name), "failed"
            with self._store.write() as c:
                c.execute("update file set text=?, note=?, status=?, tokens=? where id=?",
                          (text, note, status, count_tokens(text), id))
        except (VaultMissing, OSError):
            pass  # still marked as reading, so resume() starts it again when Vault is back

    async def wait(self, file_id: str) -> sqlite3.Row:
        if task := self._reading.get(file_id):
            await asyncio.wait([task])
        return self._store.rows("select * from file where id=?", (file_id,))[0]

    def remove(self, user_id: str, file_id: str) -> None:
        with self._store.write() as c:
            gone = c.execute("delete from file where id=? and user_id=?", (file_id, user_id)).rowcount
        if gone:
            self.sweep()

    def sweep(self) -> None:
        """Stop reading and delete whatever no longer belongs to a chat or project."""
        rows = self._store.rows("select id, sha256 from file")
        ids, wanted = {r["id"] for r in rows}, {r["sha256"] for r in rows}
        for id, task in list(self._reading.items()):
            if id not in ids:
                task.cancel()
        for path in (self._store.data / "files").iterdir():
            if path.name.removeprefix("._").split(".")[0] not in wanted:
                path.unlink(missing_ok=True)

    async def close(self) -> None:
        tasks = list(self._reading.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)

    def resume(self) -> None:
        """After a restart: read what was left unread, and clean up."""
        self.sweep()
        for row in self._store.rows("select id, name, sha256 from file where status='reading' order by created"):
            if row["id"] not in self._reading:
                self._start(row["id"], row["name"], row["sha256"])
