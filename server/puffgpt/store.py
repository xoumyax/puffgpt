"""The only door to the database. One process, one connection, one writer.

Vault is an exFAT USB drive, so the database runs with an exclusive lock and no
memory-mapped files: a sudden unplug gives an error instead of a crash.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path

KEEP_BACKUPS = 14
MARKER = ".puffgpt"

SCHEMA = """
create table schema_version(n integer not null);
create table project(
  id text primary key, user_id text not null, name text not null,
  instructions text not null default '', notes text not null default '', created real not null);
create index project_user on project(user_id);
create table chat(
  id text primary key, user_id text not null,
  project_id text references project(id) on delete cascade,
  title text not null, model text not null default '', effort text not null default '',
  web integer not null default 0, results integer not null default 10,
  memory_seen integer not null default 0, created real not null, updated real not null);
create index chat_user on chat(user_id, updated);
create table message(
  id text primary key, chat_id text not null references chat(id) on delete cascade,
  seq integer not null, role text not null check(role in ('user','assistant')),
  text text not null,
  status text not null check(status in ('done','streaming','stopped','cut_off','length','waiting','failed')),
  note text not null default '', model text, effort text, key_number integer,
  tokens_in integer not null default 0, tokens_out integer not null default 0,
  cost real not null default 0, ready_at real, created real not null,
  unique(chat_id, seq));
create table source(
  message_id text not null references message(id) on delete cascade,
  n integer not null, title text not null, url text not null, site text not null,
  primary key(message_id, n));
create table file(
  id text primary key, user_id text not null,
  chat_id text references chat(id) on delete cascade,
  project_id text references project(id) on delete cascade,
  message_id text references message(id) on delete set null,
  name text not null, sha256 text not null, bytes integer not null, kind text not null,
  tokens integer not null default 0,
  status text not null check(status in ('reading','ready','failed')),
  note text not null default '', text text not null default '',
  searched integer not null default 0, created real not null);
create index file_chat on file(chat_id);
create index file_project on file(project_id);
create index file_hash on file(sha256);
create table passage(
  id integer primary key, file_id text not null references file(id) on delete cascade,
  seq integer not null, text text not null, embedding blob);
create index passage_file on passage(file_id, seq);
create virtual table passage_fts using fts5(
  text, content='passage', content_rowid='id', tokenize='porter unicode61');
create trigger passage_added after insert on passage begin
  insert into passage_fts(rowid, text) values (new.id, new.text);
end;
create trigger passage_removed after delete on passage begin
  insert into passage_fts(passage_fts, rowid, text) values ('delete', old.id, old.text);
end;
create table memory(
  id text primary key, user_id text not null,
  project_id text references project(id) on delete cascade,
  chat_id text references chat(id) on delete set null,
  text text not null, automatic integer not null, created real not null);
create index memory_user on memory(user_id, project_id);
create table profile(
  user_id text primary key, instructions text not null default '', notes text not null default '');
create table summary(
  chat_id text primary key references chat(id) on delete cascade,
  upto_seq integer not null, text text not null);
create table spend(
  day text not null, key_id text not null, user_id text not null, allowance text not null,
  model text not null, tokens_in integer not null, tokens_out integer not null,
  cost real not null, at real not null);
create index spend_day on spend(day, key_id, allowance);
create table key_state(
  key_id text not null, allowance text not null, state text not null, until real,
  primary key(key_id, allowance));
create table setting(
  user_id text not null, name text not null, value text not null, primary key(user_id, name));
"""


class VaultMissing(Exception):
    def __init__(self) -> None:
        super().__init__("Vault is disconnected")


class AlreadyRunning(Exception):
    def __init__(self) -> None:
        super().__init__("Puffgpt is already running")


class Store:
    def __init__(self, data: Path, mount: Path | None) -> None:
        self.data = data
        self._mount = mount
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._marker: int | None = None  # an open file on the drive, to notice when it was pulled out

    @classmethod
    def open(cls, data: Path, mount: Path | None) -> Store:
        store = cls(data, mount)
        if not store._mounted():
            raise VaultMissing
        for name in ("files", "backups", "logs"):
            (data / name).mkdir(parents=True, exist_ok=True)
        (data / MARKER).touch()
        store._connect()
        return store

    def _mounted(self) -> bool:
        return self._mount is None or os.path.ismount(self._mount)

    def available(self) -> bool:
        return self._mounted() and (self.data / MARKER).is_file()

    def stale(self) -> bool:
        """True if the drive was away, even if it is back: files that were open then stay dead."""
        with self._lock:
            if self._db is None or self._marker is None:
                return True
            try:
                os.pread(self._marker, 1, 0)
                return False
            except OSError:
                return True

    def _gone(self) -> bool:
        return not self.available() or self.stale()

    def _connect(self) -> None:
        db = sqlite3.connect(
            self.data / "puffgpt.db", isolation_level=None, check_same_thread=False, timeout=1
        )
        db.row_factory = sqlite3.Row
        try:
            # The exclusive lock must come first: it is what keeps WAL off shared memory.
            for pragma in (
                "locking_mode=exclusive",
                "journal_mode=wal",
                "synchronous=full",
                "fullfsync=on",
                "mmap_size=0",
                "foreign_keys=on",
            ):
                db.execute(f"pragma {pragma}").fetchall()
            db.execute("begin exclusive")
            if not db.execute("select 1 from sqlite_master where name='schema_version'").fetchone():
                for statement in _statements(SCHEMA):
                    db.execute(statement)
                db.execute("insert into schema_version values (1)")
            db.execute("commit")
        except sqlite3.OperationalError as error:
            db.close()
            if "locked" in str(error):
                raise AlreadyRunning from error
            raise
        self._db = db
        self._marker = os.open(self.data / MARKER, os.O_RDONLY)

    def _live(self) -> sqlite3.Connection:
        if self._db is None:
            raise VaultMissing
        return self._db

    def rows(self, sql: str, args: Sequence = ()) -> list[sqlite3.Row]:
        with self._lock:
            try:
                return self._live().execute(sql, args).fetchall()
            except sqlite3.Error as error:
                if self._gone():
                    raise VaultMissing from error
                raise

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if not self.available():
                raise VaultMissing
            db = self._live()
            try:
                db.execute("begin immediate")
                yield db
                db.execute("commit")
            except BaseException as error:
                try:
                    if db.in_transaction:
                        db.execute("rollback")
                except sqlite3.Error:
                    pass
                if isinstance(error, sqlite3.Error) and self._gone():
                    raise VaultMissing from error
                raise

    def reopen(self) -> None:
        with self._lock:
            if not self.available():
                raise VaultMissing
            self.close()
            self._connect()
            result = self._live().execute("pragma integrity_check").fetchone()[0]
            if result != "ok":
                self.close()
                raise sqlite3.DatabaseError(f"The database is damaged: {result}")

    def backup(self, day: date) -> Path:
        folder = self.data / "backups"
        final = folder / f"{day.isoformat()}.db"
        draft = folder / f"{day.isoformat()}.part"
        draft.unlink(missing_ok=True)
        copy = sqlite3.connect(draft)
        try:
            with self._lock:
                self._live().backup(copy)
            copy.execute("pragma journal_mode=delete").fetchall()
        finally:
            copy.close()
        os.replace(draft, final)
        # macOS keeps "._name" companions on exFAT; skip them and clean up our own
        kept = sorted(p for p in folder.glob("*.db") if not p.name.startswith("._"))
        for old in kept[:-KEEP_BACKUPS]:
            old.unlink(missing_ok=True)
            old.with_name("._" + old.name).unlink(missing_ok=True)
        return final

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
                self._db = None
            if self._marker is not None:
                try:
                    os.close(self._marker)
                except OSError:
                    pass
                self._marker = None


def _statements(script: str) -> Iterator[str]:
    part = ""
    for line in script.splitlines(keepends=True):
        part += line
        if sqlite3.complete_statement(part):
            yield part
            part = ""
