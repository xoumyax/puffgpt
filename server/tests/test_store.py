import sqlite3
from datetime import date

import pytest

from puffgpt.store import AlreadyRunning, Store, VaultMissing


def test_refuses_when_not_a_mount(tmp_path):
    with pytest.raises(VaultMissing):
        Store.open(tmp_path / "Vault/puffgpt", mount=tmp_path / "Vault")
    assert not (tmp_path / "Vault").exists()


def test_refuses_an_ordinary_folder_where_vault_should_be(tmp_path):
    (tmp_path / "Vault").mkdir()
    with pytest.raises(VaultMissing):
        Store.open(tmp_path / "Vault/puffgpt", mount=tmp_path / "Vault")
    assert list((tmp_path / "Vault").iterdir()) == []


def test_pragmas(store):
    names = ("journal_mode", "locking_mode", "synchronous", "mmap_size", "foreign_keys", "fullfsync")
    values = [store.rows(f"pragma {p}") for p in names]
    # mmap_size returns no row when memory mapping is compiled out, which is also fine
    assert [v[0][0] if v else 0 for v in values] == ["wal", "exclusive", 2, 0, 1, 1]
    assert not list(store.data.glob("*.db-shm"))


def test_write_rolls_back(store):
    with pytest.raises(ZeroDivisionError):
        with store.write() as c:
            c.execute("insert into setting(user_id, name, value) values('u','a','1')")
            1 / 0
    assert store.rows("select * from setting where name='a'") == []


def test_data_survives_a_restart(tmp_path):
    first = Store.open(tmp_path / "d", mount=None)
    with first.write() as c:
        c.execute("insert into setting(user_id, name, value) values('u','a','1')")
    first.close()
    second = Store.open(tmp_path / "d", mount=None)
    assert second.rows("select value from setting")[0]["value"] == "1"
    second.close()


def test_second_copy_is_refused(store):
    with pytest.raises(AlreadyRunning):
        Store.open(store.data, mount=None)


def test_backup_keeps_14(store):
    with store.write() as c:
        c.execute("insert into setting(user_id, name, value) values('u','a','1')")
    for d in range(1, 21):
        store.backup(date(2027, 1, d))
    folder = store.data / "backups"
    names = sorted(p.name for p in folder.glob("[!.]*.db"))
    assert len(names) == 14 and names[0] == "2027-01-07.db" and names[-1] == "2027-01-20.db"
    assert [p for p in folder.iterdir() if p.suffix != ".db"] == []
    copy = sqlite3.connect(folder / names[-1])
    assert copy.execute("select value from setting").fetchone() == ("1",)
    copy.close()


def test_delete_project_cascades(store):
    with store.write() as c:
        c.execute("insert into project(id, user_id, name, created) values('p','u','P',0)")
        c.execute("insert into chat(id, user_id, project_id, title, created, updated) values('c','u','p','C',0,0)")
        c.execute("insert into message(id, chat_id, seq, role, text, status, created) values('m','c',1,'user','hi','done',0)")
        c.execute("insert into source(message_id, n, title, url, site) values('m',1,'t','u','s')")
        c.execute("insert into file(id, user_id, project_id, name, sha256, bytes, kind, status, created) values('f','u','p','a.txt','h',1,'txt','ready',0)")
        c.execute("insert into passage(file_id, seq, text) values('f',1,'river ecology')")
        c.execute("insert into memory(id, user_id, project_id, chat_id, text, automatic, created) values('x','u','p','c','fact',1,0)")
        c.execute("insert into summary(chat_id, upto_seq, text) values('c',1,'s')")
    assert len(store.rows("select rowid from passage_fts where passage_fts match 'river'")) == 1
    with store.write() as c:
        c.execute("delete from project where id='p'")
    for table in ("project", "chat", "message", "source", "file", "passage", "memory", "summary"):
        assert store.rows(f"select count(*) from {table}")[0][0] == 0, table
    assert store.rows("select rowid from passage_fts where passage_fts match 'river'") == []


def test_project_memory_outlives_the_chat_it_came_from(store):
    with store.write() as c:
        c.execute("insert into project(id, user_id, name, created) values('p','u','P',0)")
        c.execute("insert into chat(id, user_id, project_id, title, created, updated) values('c','u','p','C',0,0)")
        c.execute("insert into memory(id, user_id, project_id, chat_id, text, automatic, created) values('x','u','p','c','fact',1,0)")
        c.execute("delete from chat where id='c'")
    assert [tuple(r) for r in store.rows("select text, chat_id from memory")] == [("fact", None)]


def test_missing_marker_means_vault_is_gone(store):
    assert store.available()
    (store.data / ".puffgpt").unlink()
    assert not store.available()
    with pytest.raises(VaultMissing):
        with store.write() as c:
            c.execute("insert into setting(user_id, name, value) values('u','a','1')")


def test_reopen_after_the_drive_returns(store):
    with store.write() as c:
        c.execute("insert into setting(user_id, name, value) values('u','a','1')")
    (store.data / ".puffgpt").unlink()
    with pytest.raises(VaultMissing):
        store.reopen()
    (store.data / ".puffgpt").touch()
    store.reopen()
    assert store.rows("select value from setting")[0][0] == "1"


def test_a_drive_that_is_back_but_not_open_again_counts_as_away(store, monkeypatch):
    class Dead:
        in_transaction = False

        def execute(self, *_):
            raise sqlite3.OperationalError("disk I/O error")

    real = store._db
    monkeypatch.setattr(store, "_db", Dead())
    monkeypatch.setattr(store, "stale", lambda: True)
    with pytest.raises(VaultMissing), store.write():
        pass
    with pytest.raises(VaultMissing):
        store.rows("select 1")
    monkeypatch.setattr(store, "stale", lambda: False)  # then it is a real fault
    with pytest.raises(sqlite3.OperationalError):
        store.rows("select 1")
    monkeypatch.setattr(store, "_db", real)
