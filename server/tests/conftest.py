import pytest

from puffgpt.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store.open(tmp_path / "data", mount=None)
    yield s
    s.close()


class Data:
    """Short ways to put rows in the database."""

    def __init__(self, store):
        self.store, self.n = store, 0

    def _add(self, table, **values):
        self.n += 1
        id = values.pop("id", None) or f"{table}{self.n}"
        columns = {"id": id, **values}
        with self.store.write() as c:
            c.execute(f"insert into {table}({','.join(columns)}) values({','.join('?' * len(columns))})", [*columns.values()])
        return id

    def project(self, user="ann", **more):
        return self._add("project", **{"user_id": user, "name": "Project", "created": 0, **more})

    def chat(self, user="ann", project=None, **more):
        return self._add("chat", **{"user_id": user, "project_id": project, "title": "Chat", "model": "opus-5.5",
                                    "effort": "low", "created": 0, "updated": 0, **more})

    def say(self, chat, role, text, status="done", **more):
        seq = self.store.rows("select coalesce(max(seq), 0) + 1 from message where chat_id=?", (chat,))[0][0]
        return self._add("message", **{"chat_id": chat, "seq": seq, "role": role, "text": text, "status": status,
                                       "created": 0, **more})

    def file(self, text, user="ann", chat=None, project=None, message=None, **more):
        tokens = (len(text) + 3) // 4
        return self._add("file", **{
            "user_id": user, "chat_id": chat, "project_id": project, "message_id": message, "name": "a.txt",
            "sha256": "x", "bytes": len(text), "kind": "txt", "tokens": tokens, "status": "ready", "text": text,
            "created": self.n, **more})

    def memory(self, text, user="ann", project=None, automatic=0, **more):
        return self._add("memory", **{"user_id": user, "project_id": project, "text": text, "automatic": automatic,
                                      "created": self.n, **more})

    def profile(self, user="ann", instructions="", notes=""):
        with self.store.write() as c:
            c.execute("insert or replace into profile(user_id, instructions, notes) values(?,?,?)", (user, instructions, notes))


@pytest.fixture
def data(store):
    return Data(store)
