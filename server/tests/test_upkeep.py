import asyncio
import shutil
import sqlite3
import subprocess
import sys
from datetime import date
from types import SimpleNamespace

import pytest

from puffgpt.store import Store, VaultMissing
from puffgpt.upkeep import Upkeep, every


class Parts:
    """Stands in for everything that upkeep looks after, and writes down what it is asked."""

    def __init__(self, store):
        self.store, self.calls = store, []
        call = lambda name: lambda *_: self.calls.append(name)  # noqa: E731

        async def refresh():
            self.calls.append("refresh")

        async def sweep(now):
            self.calls.append(("sweep", now))

        self.runner = SimpleNamespace(flush=call("flush"), behind=False)
        self.files = SimpleNamespace(resume=call("resume"), sweep=lambda: None)
        self.catalog = SimpleNamespace(refresh=refresh)
        self.memory = SimpleNamespace(sweep=sweep)
        self.embedder = SimpleNamespace(unload_if_idle=call("idle"))


@pytest.fixture
def parts(store):
    return Parts(store)


@pytest.fixture
def upkeep(parts):
    upkeep = Upkeep(parts, say=lambda words: parts.calls.append(words), clock=lambda: 500.0, today=lambda: upkeep.day)
    upkeep.day = date(2027, 1, 5)
    return upkeep


async def test_every_minute(upkeep, parts):
    await upkeep.minute()
    assert parts.calls == ["idle", ("sweep", 500.0)]


async def test_what_could_not_be_saved_is_tried_again(upkeep, parts, caplog):
    await upkeep.vault()
    assert "flush" not in parts.calls  # nothing is waiting
    parts.runner.behind = True

    def full():
        parts.calls.append("flush")
        raise sqlite3.OperationalError("database or disk is full")

    parts.runner.flush = full
    await upkeep.vault()
    await upkeep.vault()
    assert parts.calls == ["flush", "flush"] and "Vault is back." not in parts.calls
    assert caplog.text.count("could not be saved") == 1  # said once, not every two seconds


async def test_vault_is_back_even_if_saving_fails_at_first(upkeep, parts, store):
    parts.runner.behind = True
    real, parts.runner.flush = parts.runner.flush, lambda: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error"))
    marker = store.data / ".puffgpt"
    marker.unlink()
    await upkeep.vault()
    marker.touch()
    await upkeep.vault()
    assert parts.calls[1:] == ["resume", "Vault is back."]
    parts.runner.flush = real
    await upkeep.vault()
    assert parts.calls[-1] == "flush"


async def test_daily_work_happens_once_a_day(upkeep, parts, store):
    await upkeep.daily()  # prices were just read at start, so only the backup is due
    await upkeep.daily()
    backups = store.data / "backups"
    assert (backups / "2027-01-05.db").stat().st_size > 0 and parts.calls == []
    upkeep.day = date(2027, 1, 6)
    await upkeep.daily()
    await upkeep.daily()
    assert (backups / "2027-01-06.db").exists() and parts.calls == ["refresh"]


async def test_chats_that_never_got_a_message_are_cleared_after_a_week(upkeep, parts, store):
    now, week = 500.0, 7 * 86400
    upkeep._clock = lambda: now + week
    parts.files.sweep = lambda: parts.calls.append("sweep files")
    with store.write() as c:
        for id, at in (("old", now - 1), ("new", now + 1), ("used", now - 1)):
            c.execute("insert into chat(id, user_id, title, created, updated) values(?, 'ann', '', ?, ?)", (id, at, at))
        c.execute("insert into message(id, chat_id, seq, role, text, status, created) values('m', 'used', 1, 'user', 'Hi', 'done', 1)")
    await upkeep.daily()
    assert [r["id"] for r in store.rows("select id from chat order by id")] == ["new", "used"] and "sweep files" in parts.calls


async def test_a_backup_from_earlier_today_is_kept(upkeep, store):
    (store.data / "backups/2027-01-05.db").write_bytes(b"earlier")
    await upkeep.daily()
    assert (store.data / "backups/2027-01-05.db").read_bytes() == b"earlier"


async def test_vault_comes_back(upkeep, parts, store):
    parts.runner.behind = True

    def flush():
        parts.calls.append("flush")
        parts.runner.behind = False

    parts.runner.flush = flush
    marker = store.data / ".puffgpt"
    marker.unlink()
    await upkeep.vault()
    await upkeep.vault()
    assert parts.calls == ["Vault is disconnected. Plug it back in to go on."]
    marker.touch()
    await upkeep.vault()
    await upkeep.vault()
    assert parts.calls[1:] == ["flush", "resume", "Vault is back."]
    assert store.rows("select n from schema_version")[0]["n"] == 1


async def test_a_damaged_database_is_reported_once_and_left_alone(upkeep, parts, store, monkeypatch):
    tries = []

    def damaged():
        tries.append(1)
        store.close()
        raise sqlite3.DatabaseError("The database is damaged: page 3")

    monkeypatch.setattr(store, "reopen", damaged)
    marker = store.data / ".puffgpt"
    marker.unlink()
    await upkeep.vault()
    marker.touch()
    await upkeep.vault()
    await upkeep.vault()
    assert len(tries) == 1 and "flush" not in parts.calls
    assert "database on Vault is damaged" in parts.calls[-1] and "backups" in parts.calls[-1]


async def test_one_failure_does_not_stop_the_rest(caplog):
    ran = []

    async def job():
        ran.append(1)
        if len(ran) == 1:
            raise RuntimeError("private words")
        if len(ran) == 2:
            raise VaultMissing

    task = asyncio.create_task(every(0.001, job))
    while len(ran) < 4:
        await asyncio.sleep(0.001)
    task.cancel()
    assert caplog.text.count("job failed: RuntimeError") == 1 and "private" not in caplog.text


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("hdiutil"), reason="needs macOS disk images")
async def test_a_real_drive_that_is_pulled_out(tmp_path):
    """An exFAT disk image, taken away by force while the database is open, like the real drive."""
    image, mount = tmp_path / "drive.dmg", tmp_path / "Drive"
    mount.mkdir()
    disk = lambda *a: subprocess.run(["hdiutil", *map(str, a)], check=True, capture_output=True)  # noqa: E731
    attach = lambda: disk("attach", image, "-mountpoint", mount, "-nobrowse", "-noverify")  # noqa: E731
    disk("create", "-size", "40m", "-fs", "ExFAT", "-volname", "PUFFTEST", image)
    attach()
    try:
        store = Store.open(mount / "puffgpt", mount)
        parts = Parts(store)
        upkeep = Upkeep(parts, say=parts.calls.append)
        add = "insert into project(id, user_id, name, created) values(?, 'ann', 'P', 1)"
        with store.write() as c:
            c.execute(add, ("one",))
        disk("detach", mount, "-force")
        with pytest.raises(VaultMissing), store.write() as c:
            c.execute(add, ("two",))
        assert not (mount / "puffgpt").exists()  # nothing is made on the internal disk in its place
        await upkeep.vault()
        attach()
        await upkeep.vault()
        assert "Vault is back." in parts.calls
        # Gone and back again between two looks: the open file is dead although the drive is there
        disk("detach", mount, "-force")
        attach()
        assert store.available() and store.stale()
        await upkeep.vault()
        with store.write() as c:
            c.execute(add, ("three",))
        assert [r["id"] for r in store.rows("select id from project order by id")] == ["one", "three"]
        store.close()
    finally:
        subprocess.run(["hdiutil", "detach", str(mount), "-force"], capture_output=True)
