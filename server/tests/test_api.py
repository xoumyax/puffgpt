import asyncio
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fake_clock import Clock
from fake_gateway import FakeGateway, cut_after, error, error200, reply
from starlette.testclient import TestClient

from puffgpt.api import create_app
from puffgpt.config import ApiKey, Settings

GOOD = "river stones 2027"
RESET = datetime(2027, 1, 11, 0, 5, tzinfo=UTC).timestamp()
HERE = {"origin": "http://localhost:8321"}
SECRETS = ("sk-fake", "ls-fake-secret", "s" * 43, GOOD, "$argon2id$")


class Person:
    """One browser: its own cookie, the shared server."""

    def __init__(self, box, token=None):
        self.box, self.token = box, token

    def ask(self, method, path, json=None, headers=None, **more):
        headers = {**HERE, **(headers or {})}
        if self.token:
            headers["cookie"] = f"puffgpt={self.token}"
        self.box.client.cookies.clear()
        answer = self.box.client.request(method, path, json=json, headers=headers, **more)
        self.box.bodies.append(answer.text)
        return answer

    def ok(self, method, path, json=None, **more):
        answer = self.ask(method, path, json, **more)
        assert answer.status_code == 200, (path, answer.status_code, answer.text)
        return answer.json()

    def join(self, name, password=GOOD):
        answer = self.ask("POST", "/api/signup", {"name": name, "password": password, "code": self.box.code()})
        assert answer.status_code == 200, answer.text
        self.token = answer.cookies["puffgpt"]
        return self

    def chat(self, **more):
        return self.ok("POST", "/api/chats", more)["id"]

    def say(self, chat, text="Hello there", files=()):
        turn = self.ok("POST", f"/api/chats/{chat}/messages", {"text": text, "file_ids": list(files)})["turn_id"]
        return turn, self.events(turn)

    def events(self, turn, after=0):
        body = self.ask("GET", f"/api/turns/{turn}/events?after={after}").text
        return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]

    def upload(self, name="plan.txt", data=b"My plan is to plant willow.", **where):
        return self.ask("POST", "/api/files", files={"file": (name, data)}, data=where)


class Box:
    def __init__(self, tmp_path, client, app, fake, clock):
        self.tmp, self.client, self.app, self.fake, self.clock, self.bodies = tmp_path, client, app, fake, clock, []
        self.parts = app.state.parts
        self.store = self.parts.store

    def code(self):
        return self.parts.accounts.new_code()

    def person(self, name=None):
        return Person(self).join(name) if name else Person(self)


@pytest.fixture
def box(tmp_path):
    (tmp_path / "web/dist/assets").mkdir(parents=True)
    (tmp_path / "web/dist/index.html").write_text("<!doctype html><title>Puffgpt</title><div id=root></div>")
    (tmp_path / "web/dist/assets/app.js").write_text("console.log('page')")
    settings = Settings(
        repo=tmp_path, data=tmp_path / "data", mount=None, base_url="https://gateway.example",
        keys=tuple(ApiKey(n, f"sk-fake-{n}") for n in (10, 9)), langsearch_key="ls-fake-secret",
        ngrok_domain="puff.ngrok.app", accounts=tmp_path / "accounts.json", session_secret="s" * 43)
    fake, clock = FakeGateway(), Clock()
    fake.quiet = lambda body: reply("A title")
    fake.otherwise = lambda body: reply("Hi there")
    app = create_app(settings, http=httpx.AsyncClient(transport=fake), clock=clock)
    with TestClient(app, base_url="http://localhost:8321", raise_server_exceptions=True) as client:
        yield Box(tmp_path, client, app, fake, clock)


@pytest.fixture
def ann(box):
    return box.person("Ann")


@pytest.fixture
def ben(box, ann):
    return box.person("Ben")


def routes(app):
    for route in app.routes:
        if route.path.startswith("/api/"):
            for method in sorted(route.methods - {"HEAD"}):
                yield method, route.path


# Who may come in

def test_every_route_needs_login(box):
    stranger = box.person()
    found = list(routes(box.app))
    assert len(found) > 25
    for method, path in [*found, ("GET", "/"), ("GET", "/chat/abc"), ("GET", "/api/nothing"), ("GET", "/docs"), ("GET", "/openapi.json")]:
        if path in ("/api/login", "/api/signup"):
            continue
        for token in (None, "a.1.2.3"):
            stranger.token = token
            answer = stranger.ask(method, re.sub(r"\{.*?\}", "abc", path), {} if method in ("POST", "PATCH") else None)
            assert answer.status_code == 401, (method, path)
    assert stranger.ask("GET", "/").text.startswith("<!doctype html>")  # the page itself, which then shows the login form
    assert stranger.ask("GET", "/assets/app.js").status_code == 200
    assert stranger.ask("GET", "/api/state").json() == {"error": "Log in first.", "open": True}


def test_paths_cannot_leave_the_page_folder(box):
    (box.tmp / "web/secret.txt").write_text("hidden")
    for path in ("/assets/../../secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/assets//../../accounts.json"):
        assert "hidden" not in box.person().ask("GET", path).text


def test_cookie_flags(box):
    ann = box.person("Ann")
    for headers, secure in (({}, False), ({"x-forwarded-proto": "https", "origin": "https://puff.ngrok.app"}, True)):
        cookie = ann.ask("POST", "/api/login", {"name": "Ann", "password": GOOD}, headers=headers).headers["set-cookie"].lower()
        assert all(f in cookie for f in ("httponly", "samesite=lax", "max-age=2592000", "path=/")) and ("secure" in cookie) is secure


def test_signup_and_login(box):
    stranger = box.person()
    body = {"name": "Ann", "password": GOOD, "code": "AAAAA-AAAAA"}
    assert stranger.ask("POST", "/api/signup", body).status_code == 403
    assert stranger.ask("POST", "/api/signup", body | {"code": box.code(), "password": "a" * 11}).json() == {
        "error": "Use at least 12 characters."}
    ann = box.person("Ann")
    assert ann.ok("GET", "/api/state")["person"]["name"] == "Ann"
    assert stranger.ask("POST", "/api/login", {"name": "Ann", "password": "wrong password"}).json() == {
        "error": "That name and password do not match."}
    box.person("Ben")
    answer = stranger.ask("POST", "/api/signup", body)
    assert (answer.status_code, answer.json()) == (403, {"error": "Sign-up is closed."})
    assert stranger.ask("GET", "/api/state").json()["open"] is False


def test_wrong_passwords_slow_down(box, ann, ben):
    stranger = box.person()
    for _ in range(5):
        assert stranger.ask("POST", "/api/login", {"name": "Ann", "password": "wrong password"}).status_code == 401
    answer = stranger.ask("POST", "/api/login", {"name": "Ann", "password": GOOD})
    assert (answer.status_code, answer.headers["retry-after"]) == (429, "10")
    assert ann.ask("GET", "/api/state").status_code == 200
    assert stranger.ask("POST", "/api/login", {"name": "Ben", "password": GOOD}).status_code == 200
    box.clock.now += 10
    assert stranger.ask("POST", "/api/login", {"name": "Ann", "password": GOOD}).status_code == 200


def test_a_browser_that_logged_in_before_is_not_locked_out(box, ann):
    stranger = box.person()
    first = stranger.ask("POST", "/api/login", {"name": "Ann", "password": GOOD}, headers={"x-forwarded-proto": "https"})
    known = next(c for c in first.headers.get_list("set-cookie") if c.startswith("puffgpt-device="))
    assert all(rule in known.lower() for rule in ("httponly", "secure", "samesite=lax", "path=/api/login"))
    joined = ann.ask("POST", "/api/login", {"name": "Ann", "password": GOOD}).headers.get_list("set-cookie")
    assert [c.split("=")[0] for c in joined] == ["puffgpt", "puffgpt-device"]  # the session comes first
    for _ in range(6):
        stranger.ask("POST", "/api/login", {"name": "Ann", "password": "wrong password"})
    assert stranger.ask("POST", "/api/login", {"name": "Ann", "password": GOOD}).status_code == 429
    device = {"cookie": known.split(";")[0]}
    assert stranger.ask("POST", "/api/login", {"name": "Ann", "password": GOOD}, headers=device).status_code == 200
    assert stranger.ask("GET", "/api/state", headers=device).status_code == 401


def test_a_reply_that_could_not_be_saved_is_still_shown(box, ann, monkeypatch):
    def full(turn):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(box.parts.runner, "_write", full)
    box.fake.script = [reply("Dear Professor Lee")]
    chat = ann.chat()
    ann.say(chat)
    shown = ann.ok("GET", f"/api/chats/{chat}")
    assert shown["turn_id"] is None
    assert (shown["messages"][-1]["text"], shown["messages"][-1]["status"]) == ("Dear Professor Lee", "done")


def test_logout(box, ann, ben):
    cookie = ann.ask("POST", "/api/logout").headers["set-cookie"].lower()
    assert "puffgpt=" in cookie and "max-age=0" in cookie
    assert ann.ask("POST", "/api/logout-everywhere").status_code == 200
    assert ann.ask("GET", "/api/state").status_code == 401 and ben.ask("GET", "/api/state").status_code == 200


def test_foreign_origin_refused(box, ann):
    for origin, status in (("https://evil.example", 403), ("null", 403), ("http://puff.ngrok.app", 403), ("https://puff.ngrok.app", 200),
                           ("http://localhost:8321", 200), ("http://127.0.0.1:8321", 200)):
        assert ann.ask("PATCH", "/api/profile", {"notes": "x"}, headers={"origin": origin}).status_code == status, origin
    assert box.person().ask("POST", "/api/login", {"name": "Ann", "password": GOOD}, headers={"origin": "https://evil.example"}).status_code == 403


def test_headers(ann):
    for path in ("/", "/api/state", "/assets/app.js", "/api/nothing"):
        headers = ann.ask("GET", path).headers
        rules = dict(r.strip().split(" ", 1) for r in headers["content-security-policy"].split(";"))
        assert rules["default-src"] == "'none'" and rules["script-src"] == rules["connect-src"] == "'self'"
        assert rules["img-src"] == "'self' data:" and rules["frame-ancestors"] == "'none'" and "unsafe" not in str(rules)
        assert (headers["x-frame-options"], headers["referrer-policy"], headers["x-content-type-options"]) == ("DENY", "no-referrer", "nosniff")
    assert ann.ask("GET", "/api/state").headers["cache-control"] == "no-store"


# Two people

def everything_of(person, box):
    """Makes one of everything, and returns the ids by the name each route uses."""
    project = person.ok("POST", "/api/projects", {"name": "Salmon"})["id"]
    chat = person.chat(project_id=project)
    file = person.upload(chat_id=chat).json()["id"]
    box.fake.script = [cut_after("Dear Prof")]
    turn, events = person.say(chat, "ANN-WORDS", [file])
    memory = person.ok("POST", "/api/memories", {"project_id": project, "text": "ANN-FACT"})["id"]
    return {"project_id": project, "chat_id": chat, "file_id": file, "turn_id": turn, "message_id": events[-1]["message_id"],
            "memory_id": memory}


def snapshot(store):
    return {t: [tuple(r) for r in store.rows(f"select * from {t}")] for t in ("project", "chat", "message", "file", "memory", "profile")}


BODIES = {
    ("PATCH", "/api/chats/{chat_id}"): {"title": "Taken"}, ("PATCH", "/api/projects/{project_id}"): {"name": "Taken"},
    ("PATCH", "/api/memories/{memory_id}"): {"text": "Taken"}, ("POST", "/api/chats/{chat_id}/messages"): {"text": "Hi", "file_ids": []},
    ("POST", "/api/chats/{chat_id}/read-whole"): {"file_id": "x", "question": "Hi"}}


def test_other_account_gets_404(box, ann, ben):
    ids = everything_of(ann, box)
    before = snapshot(box.store)
    tried = 0
    for method, path in routes(box.app):
        names = re.findall(r"\{(\w+)\}", path)
        if not names:
            continue
        tried += 1
        answers = []
        for values in (ids, dict.fromkeys(ids, "0" * 32)):
            answers.append(ben.ask(method, path.format(**values) + ("?model=opus-5.5" if "cost" in path else ""), BODIES.get((method, path))))
        assert [a.status_code for a in answers] == [404, 404], (method, path, [a.text for a in answers])
        assert answers[0].text == answers[1].text == '{"error":"Not found."}'
    assert tried >= 17 and snapshot(box.store) == before


def test_other_accounts_ids_inside_a_request(box, ann, ben):
    ids = everything_of(ann, box)
    mine = ben.chat()
    before = snapshot(box.store)
    for method, path, body in (
            ("POST", "/api/chats", {"project_id": ids["project_id"]}),
            ("PATCH", f"/api/chats/{mine}", {"project_id": ids["project_id"]}),
            ("POST", f"/api/chats/{mine}/messages", {"text": "Hi", "file_ids": [ids["file_id"]]}),
            ("POST", f"/api/chats/{mine}/read-whole", {"file_id": ids["file_id"], "question": "Hi"}),
            ("POST", "/api/memories", {"project_id": ids["project_id"], "text": "Hi"})):
        assert ben.ask(method, path, body).status_code == 404, path
    assert ben.upload(chat_id=ids["chat_id"]).status_code == ben.upload(project_id=ids["project_id"]).status_code == 404
    assert snapshot(box.store) == before


def test_each_person_sees_only_their_own(box, ann, ben):
    everything_of(ann, box)
    ann.ok("PATCH", "/api/profile", {"notes": "ANN-NOTES"})
    ann.ok("POST", "/api/memories", {"text": "ANN-GENERAL"})
    state = ben.ok("GET", "/api/state")
    assert state["chats"] == state["projects"] == []
    assert "ANN" not in json.dumps([state, ben.ok("GET", "/api/profile")])


def test_the_credit_is_shared(box, ann, ben):
    box.fake.script = [reply("Hi", tokens=(0, 100_000))]
    ann.say(ann.chat())
    credit = ann.ok("GET", "/api/state")["credit"]
    assert credit["left"] == pytest.approx(17.5) and credit["total"] == 19.5
    assert ben.ok("GET", "/api/state")["credit"] == credit


# Chats

def test_a_conversation(box, ann):
    chat = ann.chat()
    assert ann.ok("GET", "/api/state")["chats"] == []  # an empty chat is not listed
    box.fake.script = [reply("Dear Professor Lee", tokens=(100, 50))]
    turn, events = ann.say(chat, "Write to Prof Lee")
    assert events[0]["type"] == "start" and events[-1]["status"] == "done"
    assert ann.events(turn, after=len(events) - 1) == events[-1:]
    got = ann.ok("GET", f"/api/chats/{chat}")
    assert [(m["role"], m["text"], m["status"]) for m in got["messages"]] == [
        ("user", "Write to Prof Lee", "done"), ("assistant", "Dear Professor Lee", "done")]
    assert got["turn_id"] is None and got["messages"][1]["cost"] > 0 and got["messages"][1]["sources"] == []
    listed = ann.ok("GET", "/api/state")["chats"]
    assert [(c["id"], c["running"]) for c in listed] == [(chat, False)] and listed[0]["title"]


def test_events_are_a_stream(ann):
    chat = ann.chat()
    turn, _ = ann.say(chat)
    answer = ann.ask("GET", f"/api/turns/{turn}/events", headers={"last-event-id": "1"})
    assert answer.headers["content-type"].startswith("text/event-stream") and answer.headers["cache-control"] == "no-store"
    assert answer.text.startswith("id: 2\ndata: ")


async def test_heartbeat():
    from puffgpt.api import with_heartbeat

    async def slow():
        yield 1, {"type": "start"}
        await asyncio.sleep(0.05)
        yield 2, {"type": "end"}

    parts = [p async for p in with_heartbeat(slow(), 0.02)]
    assert parts[0].startswith("id: 1\n") and parts[-1].startswith("id: 2\n") and parts.count(": still here\n\n") == 2


def test_second_send_is_409(box, ann):
    chat, gate = ann.chat(), asyncio.Event()
    box.fake.script = [reply("Hello", gate=gate)]
    turn = ann.ok("POST", f"/api/chats/{chat}/messages", {"text": "One", "file_ids": []})["turn_id"]
    answer = ann.ask("POST", f"/api/chats/{chat}/messages", {"text": "Two", "file_ids": []})
    assert (answer.status_code, answer.json()) == (409, {"error": "This chat is still answering. Your message was not sent."})
    assert ann.ok("GET", f"/api/chats/{chat}")["turn_id"] == turn and ann.ok("GET", "/api/state")["chats"][0]["running"]
    assert ann.ok("POST", f"/api/turns/{turn}/stop") == {}
    assert ann.events(turn)[-1]["status"] == "stopped"
    assert len(ann.ok("GET", f"/api/chats/{chat}")["messages"]) == 2


def test_continue_and_again(box, ann):
    chat = ann.chat()
    box.fake.script = [cut_after("Dear Prof"), reply("essor Lee"), error(400, "bad"), reply("Fine")]
    _, events = ann.say(chat)
    id = events[-1]["message_id"]
    turn = ann.ok("POST", f"/api/messages/{id}/continue")["turn_id"]
    ann.events(turn)
    assert ann.ok("GET", f"/api/chats/{chat}")["messages"][1]["text"] == "Dear Professor Lee"
    answer = ann.ask("POST", f"/api/messages/{id}/continue")
    assert (answer.status_code, answer.json()) == (409, {"error": "Only the last unfinished reply can be continued."})
    _, events = ann.say(chat)
    assert events[-1]["status"] == "failed"
    ann.events(ann.ok("POST", f"/api/messages/{events[-1]['message_id']}/again")["turn_id"])
    assert ann.ok("GET", f"/api/chats/{chat}")["messages"][3]["text"] == "Fine"


def test_no_credit_left(box, ann):
    box.fake.script = [error200("Budget has been exceeded")] * 2
    _, events = ann.say(ann.chat())
    assert events[-1]["status"] == "waiting" and events[-1]["ready_at"] == RESET
    credit = ann.ok("GET", "/api/state")["credit"]
    assert credit["left"] == 0 and credit["ready_at"] == RESET


@pytest.mark.parametrize("body", [{"text": "  ", "file_ids": []}, {"text": 5, "file_ids": []}, {}, {"text": "a", "file_ids": [], "more": 1}])
def test_bad_messages(box, ann, body):
    answer = ann.ask("POST", f"/api/chats/{ann.chat()}/messages", body)
    assert answer.status_code == 422 and set(answer.json()) == {"error"}


def test_settings_of_a_chat(ann):
    chat = ann.chat()
    first = ann.ok("GET", f"/api/chats/{chat}")["chat"]
    assert (first["model"], first["effort"], first["web"], first["results"]) == ("opus-5.5", "medium", False, 10)
    ann.ok("PATCH", f"/api/chats/{chat}", {"model": "gemini-4-argon", "effort": "high", "web": True, "results": 25, "title": " My chat "})
    got = ann.ok("GET", f"/api/chats/{chat}")["chat"]
    assert (got["model"], got["effort"], got["web"], got["results"], got["title"]) == ("gemini-4-argon", "high", True, 25, "My chat")
    again = ann.ok("GET", f"/api/chats/{ann.chat()}")["chat"]  # a new chat starts with the last used settings
    assert (again["model"], again["effort"], again["web"], again["results"]) == ("gemini-4-argon", "high", True, 25)
    for bad in ({"model": "gpt-9"}, {"effort": "huge"}, {"results": 11}, {"title": ""}, {"title": None}, {"model": None}):
        assert ann.ask("PATCH", f"/api/chats/{chat}", bad).status_code == 422, bad


def test_medium_refused_for_mistral(ann):
    chat = ann.chat()
    assert ann.ok("PATCH", f"/api/chats/{chat}", {"model": "mistral-medium-3.5"})["effort"] == "low"
    answer = ann.ask("PATCH", f"/api/chats/{chat}", {"effort": "medium"})
    assert (answer.status_code, answer.json()) == (422, {"error": "Mistral Medium 3.5 has no medium effort."})


def test_move_rules(ann):
    a, b = (ann.ok("POST", "/api/projects", {"name": n})["id"] for n in "AB")
    chat = ann.chat()
    assert ann.ok("PATCH", f"/api/chats/{chat}", {"project_id": a})["project_id"] == a
    for target in (b, None):
        answer = ann.ask("PATCH", f"/api/chats/{chat}", {"project_id": target})
        assert (answer.status_code, answer.json()) == (409, {"error": "This chat already belongs to a project."})


def test_delete_a_chat_that_is_answering(box, ann):
    chat, gate = ann.chat(), asyncio.Event()
    box.fake.script = [reply("Hello", gate=gate)]
    ann.upload(chat_id=chat)
    ann.ok("POST", f"/api/chats/{chat}/messages", {"text": "One", "file_ids": []})
    ann.ok("DELETE", f"/api/chats/{chat}")
    assert ann.ask("GET", f"/api/chats/{chat}").status_code == 404
    assert box.store.rows("select * from message") == [] and list((box.store.data / "files").iterdir()) == []


# Files

def test_upload(box, ann):
    chat = ann.chat()
    got = ann.upload(chat_id=chat).json()
    assert (got["name"], got["status"], got["tokens"], got["note"]) == ("plan.txt", "ready", 7, "")
    assert ann.ok("GET", f"/api/files/{got['id']}")["status"] == "ready"
    assert [f["id"] for f in ann.ok("GET", f"/api/chats/{chat}")["files"]] == [got["id"]]  # not sent yet
    box.fake.script = [reply("ok")]
    ann.say(chat, "Check this", [got["id"]])
    view = ann.ok("GET", f"/api/chats/{chat}")
    assert view["files"] == [] and view["messages"][0]["files"][0]["name"] == "plan.txt"
    assert "plant willow" in box.fake.requests[0].json["messages"][0]["content"]


@pytest.mark.parametrize("name,data,status,words", [
    ("a.png", b"\x89PNG", 422, "Choose a PDF, TXT or MD file."), ("b.txt", b"a" * (10 * 1024 * 1024), 422, "b.txt is too large")])
def test_bad_uploads(ann, name, data, status, words):
    answer = ann.upload(name, data, chat_id=ann.chat())
    assert answer.status_code == status and answer.json()["error"].startswith(words)


def test_upload_needs_one_place(ann):
    chat, project = ann.chat(), ann.ok("POST", "/api/projects", {"name": "P"})["id"]
    assert ann.upload().status_code == ann.upload(chat_id=chat, project_id=project).status_code == 422
    assert ann.upload(project_id=project).status_code == 200


def test_upload_over_limit_stops_early(box, ann):
    sent = 0

    def body():
        nonlocal sent
        for _ in range(50):
            sent += 1
            yield b"a" * 1024 * 1024

    chat = ann.chat()
    answer = ann.ask("POST", "/api/files", headers={"content-type": "multipart/form-data; boundary=x", "content-length": str(50 * 1024 * 1024)},
                     content=b"")
    assert (answer.status_code, answer.json()) == (413, {"error": "That is too large. Choose a file under 10 MB."})
    assert ann.ask("POST", f"/api/chats/{chat}/messages", headers={"content-type": "application/json"}, content=body()).status_code == 413
    assert ann.ask("PATCH", "/api/profile", {"notes": "x" * 2_000_000}).status_code == 413


async def test_the_limit_counts_what_really_arrives():
    from puffgpt.api import TooLarge, limited

    taken = 0

    async def receive():
        nonlocal taken
        taken += 1
        return {"type": "http.request", "body": b"a" * 100, "more_body": True}

    counted = limited(receive, 1000)
    with pytest.raises(TooLarge):
        while True:
            await counted()
    assert taken == 11


def test_whole_file(box, ann):
    chat, other = ann.chat(), ann.chat()
    file = ann.upload("long.txt", b"The river runs past the mill. " * 5_000, chat_id=chat).json()
    cost = ann.ok("GET", f"/api/files/{file['id']}/whole-cost?model=opus-5.5")
    assert 0.2 < cost["cost"] < 0.6 and cost["parts"] == 2
    assert ann.ask("GET", f"/api/files/{file['id']}/whole-cost?model=nope").status_code == 422
    assert ann.ask("POST", f"/api/chats/{other}/read-whole", {"file_id": file["id"], "question": "Aims?"}).status_code == 404
    turn = ann.ok("POST", f"/api/chats/{chat}/read-whole", {"file_id": file["id"], "question": "Aims?"})["turn_id"]
    assert ann.events(turn)[-1]["status"] == "done" and len(box.fake.requests) == 3


def test_a_file_that_was_only_searched_says_so(box, ann):
    chat = ann.chat()
    long = ann.upload("long.txt", b"The river runs past the mill. " * 9_000, chat_id=chat).json()
    short = ann.upload(chat_id=chat).json()
    assert long["searched"] is False
    ann.say(chat, "Where does the river run?", [long["id"], short["id"]])
    files = ann.ok("GET", f"/api/chats/{chat}")["messages"][0]["files"]
    assert {f["name"]: f["searched"] for f in files} == {"long.txt": True, "plan.txt": False}


# Projects, profile and memory

def test_projects(box, ann):
    project = ann.ok("POST", "/api/projects", {"name": " River study "})["id"]
    ann.ok("PATCH", f"/api/projects/{project}", {"instructions": "Be brief", "notes": "Due in March"})
    chat = ann.chat(project_id=project)
    ann.say(chat)
    ann.upload(project_id=project)
    memory = ann.ok("POST", "/api/memories", {"project_id": project, "text": "Due 1 March"})
    got = ann.ok("GET", f"/api/projects/{project}")
    assert (got["name"], got["instructions"], got["notes"], got["counts"]) == ("River study", "Be brief", "Due in March", {"chats": 1, "files": 1})
    assert [m["text"] for m in got["memories"]] == ["Due 1 March"] and got["files"][0]["name"] == "plan.txt"
    assert [c["id"] for c in got["chats"]] == [chat]
    assert [p["name"] for p in ann.ok("GET", "/api/state")["projects"]] == ["River study"]
    ann.ok("PATCH", f"/api/memories/{memory['id']}", {"text": "Due 2 March"})
    ann.ok("POST", f"/api/memories/{memory['id']}/share")
    assert [f["text"] for f in ann.ok("GET", "/api/profile")["facts"]] == ["Due 2 March"]
    ann.ok("DELETE", f"/api/projects/{project}")
    assert ann.ask("GET", f"/api/chats/{chat}").status_code == 404 and list((box.store.data / "files").iterdir()) == []
    assert len(ann.ok("GET", "/api/profile")["facts"]) == 1


def test_profile(ann):
    assert ann.ok("GET", "/api/profile") == {"name": "Ann", "instructions": "", "notes": "", "facts": []}
    ann.ok("PATCH", "/api/profile", {"instructions": "British English"})
    ann.ok("PATCH", "/api/profile", {"notes": "Ecology"})
    got = ann.ok("GET", "/api/profile")
    assert (got["instructions"], got["notes"]) == ("British English", "Ecology")
    id = ann.ok("POST", "/api/memories", {"text": "Likes rivers"})["id"]
    ann.ok("DELETE", f"/api/memories/{id}")
    assert ann.ok("GET", "/api/profile")["facts"] == []
    answer = ann.ask("POST", "/api/memories", {"text": " "})
    assert (answer.status_code, answer.json()) == (422, {"error": "Write something to remember."})


def test_state(ann):
    state = ann.ok("GET", "/api/state")
    assert set(state) == {"person", "vault", "search", "projects", "chats", "models", "credit", "last"}
    mistral, opus = state["models"][-1], state["models"][0]
    assert len(state["models"]) == 9 and mistral["efforts"] == ["low", "high"] and opus["efforts"] == ["low", "medium", "high"]
    assert opus["effort_note"] and opus["maker"] == "Claude" and state["search"] is True and state["vault"] is True
    assert [k["number"] for k in state["credit"]["keys"]] == [10, 9]


# Trouble

def test_vault_missing(box, ann):
    chat = ann.chat()
    (box.store.data / ".puffgpt").unlink()
    for method, path, body in (("POST", f"/api/chats/{chat}/messages", {"text": "Hi", "file_ids": []}), ("POST", "/api/chats", {}),
                               ("PATCH", "/api/profile", {"notes": "x"})):
        answer = ann.ask(method, path, body)
        assert (answer.status_code, answer.json()) == (503, {"error": "Vault is disconnected"}), path
    assert ann.upload(chat_id=chat).status_code == 503
    assert ann.ok("GET", "/api/state")["vault"] is False
    assert box.person().ask("POST", "/api/login", {"name": "Ann", "password": GOOD}).status_code == 200
    box.store.close()  # as when the drive is really gone
    state = ann.ok("GET", "/api/state")
    assert state["vault"] is False and state["chats"] == [] and state["person"]["name"] == "Ann"
    assert ann.ask("GET", f"/api/chats/{chat}").status_code == 503


def test_unexpected_errors_are_plain(box, ann, caplog, monkeypatch):
    def broken(*_):
        raise RuntimeError("private words sk-fake-10")

    monkeypatch.setattr(box.parts.memory, "items", broken)
    answer = ann.ask("GET", "/api/profile")
    assert (answer.status_code, answer.json()) == (500, {"error": "Something went wrong on this Mac. Try again."})
    assert "RuntimeError" in caplog.text and "private words" not in caplog.text


def test_no_secrets_anywhere(box, ann, caplog):
    caplog.set_level("DEBUG")
    chat = ann.chat()
    box.fake.script = [error(403, "odd sk-fake-10aaaaaaaa"), reply("PRIVATE-REPLY"), error(400, "bad sk-fake-9bbbbbbbb")]
    ann.say(chat, "PRIVATE-WORDS")
    ann.say(chat, "PRIVATE-WORDS")
    ann.upload(chat_id=chat)
    box.person().ask("POST", "/api/login", {"name": "Ann", "password": 5, "more": GOOD})
    box.person().ask("POST", "/api/login", {"name": "Ann", "password": GOOD + "!"})
    for secret in SECRETS:
        assert not [b for b in box.bodies if secret in b], secret
        assert secret not in caplog.text
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("puffgpt"))
    assert "PRIVATE" not in ours


def test_restart_picks_up_where_it_was(box, ann, tmp_path):
    chat = ann.chat()
    ann.say(chat)
    with box.store.write() as c:
        c.execute("update message set status='streaming', text='Hel' where role='assistant'")
    box.parts.runner.recover()
    assert ann.ok("GET", f"/api/chats/{chat}")["messages"][1]["status"] == "cut_off"
    assert Path(box.parts.accounts.path).exists()


def test_a_message_with_half_an_emoji_is_taken(box, ann):
    box.fake.script = [reply("ok")]
    chat = ann.chat()
    answer = ann.ask("POST", f"/api/chats/{chat}/messages", content=b'{"text": "Hi \\ud83d there"}',
                     headers={"content-type": "application/json"})
    assert answer.status_code == 200, answer.text
    ann.events(answer.json()["turn_id"])
    assert ann.ok("GET", f"/api/chats/{chat}")["messages"][0]["text"] == "Hi \ufffd there"
