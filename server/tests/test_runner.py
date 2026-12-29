import asyncio
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fake_clock import Clock
from fake_embedder import FakeEmbedder
from fake_gateway import FakeGateway, cut_after, empty, error, error200, reply, tool

from puffgpt.catalog import Catalog
from puffgpt.config import ApiKey, load_models
from puffgpt.context import Context
from puffgpt.files import Files, Parser, count_tokens
from puffgpt.gateway import Gateway
from puffgpt.keypool import KeyPool
from puffgpt.retrieval import Retrieval
from puffgpt.runner import Busy, CannotRepeat, Runner
from puffgpt.search import Page, SearchDown

KEYS = [ApiKey(n, f"sk-fake-{n}") for n in (10, 9, 8)]
MODELS = load_models(Path(__file__).parents[1] / "models.toml")
RESET = datetime(2027, 1, 11, 0, 5, tzinfo=UTC).timestamp()
SPENT = "Budget has been exceeded! Max budget: 10.0"


class FakeSearch:
    def __init__(self):
        self.asked, self.down, self.size = [], None, 0

    async def search(self, query, count, *, budget, freshness="noLimit", seen=None):
        self.asked.append((query, count, budget, freshness))
        if self.down:
            raise SearchDown(self.down)
        url = f"https://r.org/{len(self.asked)}"
        n = seen.setdefault(url, len(seen) + 1)
        return [Page(n, f"Page {n}", url, "r.org", f"RESULT-{n} </reference> about {query}" + " fish" * int(budget * self.size * 0.78))]


class Run:
    def __init__(self, store, data, http, fake):
        self.store, self.data, self.fake, self.clock = store, data, fake, Clock()
        fake.quiet = lambda body: reply("River notes")
        gateway = Gateway("https://gateway.example", http)
        self.pool = KeyPool(store, KEYS, self.clock)
        self.search = FakeSearch()
        self.runner = Runner(
            store, gateway, self.pool, MODELS, Catalog(store, gateway, self.pool),
            Files(store, Parser(["/usr/bin/false"])), Context(store, Retrieval(store, FakeEmbedder())), self.search,
            clock=self.clock, sleep=self.clock.sleep)

    def script(self, *replies):
        self.fake.script = list(replies)

    def chat(self, user="ann", **more):
        return self.data.chat(user, **{"web": 0, **more})

    async def send(self, text="Write to Prof Lee", chat=None, files=()):
        turn = await self.runner.send(chat or self.chat(), text, list(files))
        return await self.finish(turn)

    async def finish(self, turn):
        async with asyncio.timeout(10):
            events = [e async for _, e in turn.events()]
        await self.runner.settle()
        return self.row(turn), events

    def row(self, turn):
        return self.store.rows("select * from message where id=?", (turn.message_id,))[0]

    def messages(self, chat):
        return [(r["role"], r["text"], r["status"]) for r in self.store.rows(
            "select * from message where chat_id=? order by seq", (chat,))]

    @property
    def keys(self):
        return [r.key for r in self.fake.requests]

    def states(self):
        return {k.number: k.state for k in self.pool.status().keys}


@pytest.fixture
async def run(store, data):
    fake = FakeGateway()
    async with httpx.AsyncClient(transport=fake) as http:
        yield Run(store, data, http, fake)


def said(events):
    return "".join(e["text"] for e in events if e["type"] == "text")


async def test_a_simple_reply(run):
    run.script(reply("Dear Professor Lee", tokens=(100, 50), think=2))
    chat = run.chat(effort="high")
    row, events = await run.send(chat=chat)
    assert (row["text"], row["status"], row["model"], row["effort"], row["key_number"]) == (
        "Dear Professor Lee", "done", "opus-5.5", "high", 10)
    assert (row["tokens_in"], row["tokens_out"], row["cost"]) == (100, 50, pytest.approx(0.0014))
    assert [e["type"] for e in events][:3] == ["start", "thinking", "text"]
    assert said(events) == "Dear Professor Lee"
    assert events[-1] == {"type": "end", "status": "done", "message_id": row["id"]}
    assert run.messages(chat)[0] == ("user", "Write to Prof Lee", "done")
    assert run.fake.requests[0].json["max_tokens"] == 32000


async def test_switches_key_before_first_word(run):
    run.script(error200(SPENT), reply("Hello"))
    chat = run.chat()
    row, events = await run.send(chat=chat)
    assert (row["text"], row["status"], run.keys, row["key_number"]) == ("Hello", "done", [10, 9], 9)
    assert len(run.messages(chat)) == 2 and run.states()[10] == "spent"
    assert run.store.rows("select count(*) from spend where model='opus-5.5'")[0][0] == 1  # the refusal cost nothing


async def test_cut_off_keeps_text(run):
    run.script(cut_after("Dear Prof"))
    row, events = await run.send()
    assert (row["text"], row["status"], len(run.fake.requests)) == ("Dear Prof", "cut_off", 1)
    assert events[-1]["status"] == "cut_off"


async def test_cut_off_is_still_charged(run):
    run.script(cut_after("Dear Prof " * 40))
    row, _ = await run.send()
    spent = run.store.rows("select * from spend where model='opus-5.5'")
    assert len(spent) == 1 and spent[0]["tokens_out"] == 100 and spent[0]["tokens_in"] > 100
    assert row["cost"] == spent[0]["cost"] > 0


async def test_go_on_appends(run):
    run.script(cut_after("Dear Prof"))
    chat = run.chat()
    row, _ = await run.send(chat=chat)
    run.script(reply("essor Lee"))
    row, events = await run.finish(await run.runner.go_on(row["id"]))
    assert (row["text"], row["status"]) == ("Dear Professor Lee", "done")
    assert events[0] == {"type": "start", "message_id": row["id"], "text": "Dear Prof"} and said(events) == "essor Lee"
    sent = run.fake.requests[1].json["messages"]
    assert sent[-2] == {"role": "assistant", "content": "Dear Prof"} and "exactly where it stopped" in sent[-1]["content"]
    assert len(run.messages(chat)) == 2


async def test_go_on_after_an_empty_cut_off_starts_again(run):
    chat = run.chat()
    run.data.say(chat, "user", "Hi")
    id = run.data.say(chat, "assistant", "", status="cut_off")
    run.script(reply("Hello"))
    row, _ = await run.finish(await run.runner.go_on(id))
    assert row["text"] == "Hello" and run.fake.requests[0].json["messages"][-1]["content"] == "Hi"


async def test_searches_then_answers(run):
    run.script(tool("elwha dam", text="Let me check."), reply("It fell in 2014 [1].", tokens=(200, 20)))
    row, events = await run.send(chat=run.chat(web=1, results=25))
    assert run.search.asked == [("elwha dam", 25, 8_000, "noLimit")]
    assert row["text"] == "Let me check.\n\nIt fell in 2014 [1]." and (row["tokens_in"], row["tokens_out"]) == (210, 25)
    assert {"type": "search", "query": "elwha dam"} in events
    source = {"n": 1, "title": "Page 1", "url": "https://r.org/1", "site": "r.org"}
    assert {"type": "sources", "items": [source]} in events
    assert [dict(r) for r in run.store.rows("select n, title, url, site from source")] == [source]
    sent = run.fake.requests[1].json["messages"]
    assert sent[-2]["tool_calls"][0]["function"]["name"] == "web_search" and sent[-2]["content"] == "Let me check."
    assert (sent[-1]["role"], sent[-1]["tool_call_id"]) == ("tool", "call_0")
    assert "RESULT-1" in sent[-1]["content"] and sent[-1]["content"].count("</reference") == 1


async def test_extra_goes_back_unchanged(run):
    extra = {"google": {"thought_signature": "abc"}}
    run.script(tool("x", extra=extra), reply("Done"))
    await run.send(chat=run.chat(web=1, model="gemini-4-argon"))
    assert run.fake.requests[1].json["messages"][-2]["tool_calls"][0]["extra_content"] == extra


async def test_no_search_tool_when_the_switch_is_off(run):
    run.script(reply("ok"))
    await run.send()
    assert "tools" not in run.fake.requests[0].json


async def test_switch_between_search_and_answer(run):
    run.script(tool("x"), error(429, "Daily usage limit reached"), reply("Found it"))
    row, _ = await run.send(chat=run.chat(web=1))
    assert (row["status"], row["text"], run.keys) == ("done", "Found it", [10, 10, 9])
    assert run.fake.requests[1].json["messages"] == run.fake.requests[2].json["messages"]
    assert len(run.search.asked) == 1


async def test_same_unknown_error_twice_stops(run):
    run.script(error(403, "odd"), error(403, "odd"))
    row, _ = await run.send()
    assert (row["status"], len(run.fake.requests)) == ("failed", 2) and "odd" in row["note"]
    assert set(run.states().values()) == {"ready"}  # one bad message must not use up the keys


async def test_an_unknown_error_on_one_key_only_rests_that_key(run):
    run.script(error(403, "odd"), reply("Fine"))
    row, _ = await run.send()
    assert row["status"] == "done" and run.states() == {10: "cooling", 9: "ready", 8: "ready"}


async def test_request_error_is_not_retried(run):
    run.script(error(400, "maximum context length exceeded"))
    row, events = await run.send()
    assert (row["status"], len(run.fake.requests)) == ("failed", 1) and "context length" in row["note"]
    assert set(run.states().values()) == {"ready"}
    assert events[-1]["note"] == row["note"]


async def test_a_refused_key_is_skipped(run):
    run.script(error(401, "token is invalid"), reply("ok"))
    row, _ = await run.send()
    assert row["status"] == "done" and run.states()[10] == "rejected"


async def test_rate_limit_backs_off(run):
    run.script(*[error(429, "Rate Limit Reached")] * 4, reply("ok"))
    row, _ = await run.send()
    assert (run.keys, row["status"]) == ([10] * 4 + [9], "done")
    assert run.clock.slept == [2, 4, 8] and run.states()[10] == "cooling"


async def test_a_limit_on_every_key_is_not_the_keys_fault(run):
    run.script(*[error(429, "Resource has been exhausted (e.g. check quota).")] * 6, reply("ok"))
    row, _ = await run.send()
    assert (row["status"], row["note"]) == ("failed", "TAMU is not answering right now. Try again in a moment.")
    assert run.keys == [10] * 4 + [9, 8] and run.clock.slept == [2, 4, 8]
    assert set(run.states().values()) == {"ready"}  # so another model can answer at once
    assert (await run.send())[0]["status"] == "done"


async def test_keys_that_were_refused_for_a_moment_come_back(run):
    run.script(*[error(401, "token is invalid")] * 3, reply("ok"))
    row, _ = await run.send()
    assert row["status"] == "done" and set(run.states().values()) == {"ready"}


async def test_refused_keys_come_back_although_another_key_is_spent(run):
    run.script(error200(SPENT), *[error(401, "token is invalid")] * 2, reply("ok"))
    row, _ = await run.send()
    assert row["status"] == "done" and run.states() == {10: "spent", 9: "ready", 8: "ready"}


async def test_keys_that_stay_refused_are_asked_about_once_a_message(run):
    run.script(*[error(401, "token is invalid")] * 6)
    row, _ = await run.send()
    assert (row["status"], row["note"]) == ("waiting", "No TAMU key is working. Check the keys in tamu.env.")
    assert len(run.fake.requests) == 6
    run.script(reply("ok"))
    assert (await run.send())[0]["status"] == "done"


async def test_a_reply_that_cannot_be_saved_still_ends(run, monkeypatch):
    chat, real = run.chat(), run.runner._write

    def full(turn):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(run.runner, "_write", full)
    run.script(reply("Dear Professor Lee"))
    turn = await run.runner.send(chat, "Hi", [])
    async with asyncio.timeout(5):
        events = [e async for _, e in turn.events()]
    assert events[-1]["type"] == "end" and said(events) == "Dear Professor Lee"
    assert run.runner.active(chat) is None and run.runner.unsaved(turn.message_id) is turn
    monkeypatch.setattr(run.runner, "_write", real)
    run.runner.flush()
    assert (run.row(turn)["text"], run.row(turn)["status"]) == ("Dear Professor Lee", "done")
    assert run.runner.unsaved(turn.message_id) is None
    run.script(reply("ok"))
    assert (await run.send(chat=chat))[0]["status"] == "done"


async def test_nothing_that_goes_wrong_at_the_end_keeps_a_chat_busy(run, monkeypatch):
    def broken(turn, last=False):
        raise RuntimeError

    chat = run.chat()
    run.script(reply("Dear Professor Lee"))
    monkeypatch.setattr(run.runner, "_save", broken)
    turn = await run.runner.send(chat, "Hi", [])
    async with asyncio.timeout(5):
        events = [e async for _, e in turn.events()]
    assert events[-1]["type"] == "end" and run.runner.active(chat) is None


async def test_a_chat_that_cannot_be_named_is_still_answered(run, monkeypatch):
    def gone(*_):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(run.runner, "_name", gone)
    run.script(reply("ok"))
    chat = run.chat()
    assert (await run.send(chat=chat))[0]["status"] == "done" and run.runner.active(chat) is None


async def test_an_emoji_that_arrives_in_two_halves_is_saved_whole(run):
    whole = reply("....")
    whole.chunks[0:1] = [{"choices": [{"delta": {"content": half}}]} for half in ("Well done \ud83c", "\udf31")]
    run.script(whole)
    row, _ = await run.send()
    assert (row["status"], row["text"]) == ("done", "Well done \U0001f331")


async def test_the_next_message_saves_an_earlier_reply_first(run, monkeypatch):
    chat, real = run.chat(), run.runner._write

    def full(turn):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(run.runner, "_write", full)
    run.script(reply("The first reply"), reply("The second reply"))
    turn = await run.runner.send(chat, "Hi", [])
    async with asyncio.timeout(5):
        [e async for _, e in turn.events()]
    monkeypatch.setattr(run.runner, "_write", real)
    await run.send("Go on", chat=chat)
    assert [t for _, t, _ in run.messages(chat)] == ["Hi", "The first reply", "Go on", "The second reply"]
    assert "The first reply" in json.dumps(run.fake.requests[-1].json["messages"])


async def test_retry_after_is_used_unless_long(run):
    run.script(error(429, "slow", retry_after="5"), error(429, "slow", retry_after="600"), reply("ok"))
    await run.send()
    assert run.clock.slept == [5] and run.keys == [10, 10, 9]


async def test_brief_trouble_is_retried(run):
    run.script(error(503, "busy"), empty("stop"), reply("ok"))
    row, _ = await run.send()
    assert row["status"] == "done" and run.keys == [10, 10, 10]


async def test_lasting_trouble_fails_plainly(run):
    run.script(*[error(503, "busy")] * 3)
    row, _ = await run.send()
    assert (row["status"], row["note"]) == ("failed", "TAMU is not answering right now. Try again in a moment.")


async def test_empty_length_reply_retries_once_bigger(run):
    run.script(empty("length"), reply("ok"))
    row, _ = await run.send()
    assert [r.json["max_tokens"] for r in run.fake.requests] == [16_000, 32_000] and row["status"] == "done"
    assert run.store.rows("select count(*) from spend where model='opus-5.5'")[0][0] == 2


async def test_thinking_that_never_ends_says_so(run):
    run.script(empty("length"), empty("length"))
    row, _ = await run.send()
    assert row["status"] == "failed" and "lower effort" in row["note"]


async def test_no_keys_left(run):
    run.script(*[error200(SPENT)] * 3)
    chat = run.chat()
    row, events = await run.send(chat=chat)
    assert (row["status"], row["ready_at"], events[-1]["ready_at"]) == ("waiting", RESET, RESET)
    assert run.messages(chat) == [("user", "Write to Prof Lee", "done"), ("assistant", "", "waiting")]
    run.clock.set("2027-01-11 00:06")
    run.script(reply("Here it is"))
    row, _ = await run.finish(await run.runner.again(row["id"]))
    assert (row["status"], row["text"], row["ready_at"], row["note"]) == ("done", "Here it is", None, "")
    assert len(run.messages(chat)) == 2 and run.fake.requests[-1].json["messages"][-1]["content"] == "Write to Prof Lee"


async def test_only_the_last_unfinished_reply_can_be_repeated(run):
    chat = run.chat()
    run.script(reply("One"), error(400, "bad"), reply("Three"))
    first, _ = await run.send(chat=chat)
    second, _ = await run.send(chat=chat)
    with pytest.raises(CannotRepeat):
        await run.runner.again(first["id"])
    third, _ = await run.send(chat=chat)
    for id in (second["id"], third["id"]):
        with pytest.raises(CannotRepeat):
            await run.runner.again(id)
        with pytest.raises(CannotRepeat):
            await run.runner.go_on(id)


async def test_four_searches_at_most(run):
    run.script(*[tool(f"q{n}") for n in range(4)], reply("Enough"))
    row, _ = await run.send(chat=run.chat(web=1))
    assert row["text"] == "Enough" and len(run.search.asked) == 4
    assert ["tools" in r.json for r in run.fake.requests] == [True] * 4 + [False]


async def test_all_searches_together_stay_within_their_room(run):
    run.search.size = 1.0  # every search fills the room it was given
    run.script(*[tool(f"q{n}") for n in range(4)], reply("Enough"))
    await run.send(chat=run.chat(web=1))
    found = [m["content"] for m in run.fake.requests[-1].json["messages"] if m["role"] == "tool"]
    assert len(found) == 4 and all(len(f) > 400 for f in found)
    assert 11_000 < sum(count_tokens(f) for f in found) < 12_200


async def test_many_searches_in_one_go_still_count(run):
    run.script(tool("salmon", calls=6), reply("Enough"))
    row, _ = await run.send(chat=run.chat(web=1))
    assert len(run.search.asked) == 4 and row["status"] == "done"
    sent = run.fake.requests[1].json
    assert sum(m["role"] == "tool" for m in sent["messages"]) == 6 and "tools" not in sent


async def test_search_down_is_said(run):
    run.search.down = "Web search did not answer."
    run.script(tool("x"), reply("From memory"))
    row, events = await run.send(chat=run.chat(web=1))
    assert {"type": "notice", "text": "Web search did not answer."} in events
    assert "did not answer" in run.fake.requests[1].json["messages"][-1]["content"] and row["status"] == "done"


async def test_length_status(run):
    run.script(reply("A long text", finish="length"))
    row, _ = await run.send()
    assert (row["status"], row["text"]) == ("length", "A long text")


async def test_stop(run):
    gate = asyncio.Event()
    run.script(reply("Dear Professor Lee", gate=gate))
    turn = await run.runner.send(run.chat(), "Hi", [])
    async for _, event in turn.events():
        if event["type"] == "text" and event["text"].endswith("ee"):
            break
    run.runner.stop(turn.id)
    row, events = await run.finish(turn)
    assert (row["status"], row["text"]) == ("stopped", "Dear Professor Lee") and events[-1]["status"] == "stopped"
    assert run.fake.requests[0].closed_early
    assert run.store.rows("select count(*) from spend where model='opus-5.5'")[0][0] == 1
    run.script(reply("ok"))
    assert (await run.send(chat=turn.chat_id))[0]["status"] == "done"  # the chat is free again


async def test_reader_can_leave_and_return(run):
    run.script(reply("one two three four five six"))
    turn = await run.runner.send(run.chat(), "Hi", [])
    first = []
    async for n, event in turn.events():
        first.append((n, event))
        if n == 3:
            break
    rest = [pair async for pair in turn.events(after=3)]
    everything = [pair async for pair in turn.events()]
    assert first + rest == everything and [n for n, _ in everything] == list(range(1, len(everything) + 1))
    assert run.runner.turn(turn.id) is turn and run.runner.active(turn.chat_id) is None


async def test_text_is_saved_while_it_streams(run):
    gate = asyncio.Event()
    run.script(reply("Dear Professor Lee", gate=gate))
    turn = await run.runner.send(run.chat(), "Hi", [])
    async for _, event in turn.events():
        run.clock.now += 2
        if event["type"] == "text" and event["text"].endswith("ee"):
            break
    assert run.row(turn)["text"].startswith("Dear") and run.row(turn)["status"] == "streaming"
    gate.set()
    await run.finish(turn)


async def test_long_paste_becomes_file(run):
    run.script(reply("Read it"))
    text = "The river runs on. " * 2632
    chat = run.chat()
    await run.send(text[:50_000], chat=chat)
    file = run.store.rows("select * from file")[0]
    assert (file["name"], file["text"], file["chat_id"], file["user_id"]) == ("Pasted text.txt", text[:50_000], chat, "ann")
    said, *_ = run.messages(chat)
    assert said[1] == text[:200] + "…"
    assert text[:50_000] in run.fake.requests[0].json["messages"][0]["content"]


@pytest.mark.parametrize("start,kept", [
    ("\x1b[1mBold", "[1mBold"), ("One\x0bTwo\x0cThree\r\nFour\rFive", "One\nTwo\nThree\nFour\nFive"), ("%PDF-1.7", "%PDF-1.7"),
    ("half an emoji \ud83d", "half an emoji \ufffd"), ("nothing\x00here", "nothinghere")])
async def test_whatever_is_pasted_is_taken(run, start, kept):
    run.script(reply("Read it"), reply("Read it"))
    chat = run.chat()
    await run.send(f"{start} The river", chat=chat)
    assert run.messages(chat)[0][1] == f"{kept} The river"
    await run.send(start + " The river runs on." * 3000, chat=chat)
    file = run.store.rows("select * from file")[0]
    assert (file["name"], file["status"]) == ("Pasted text.txt", "ready") and file["text"].startswith(f"{kept} The river runs on.")


async def test_files_are_tied_to_their_message(run):
    chat = run.chat()
    mine, bens = run.data.file("My plan", chat=chat, name="plan.txt"), run.data.file("Secret", user="ben", chat=run.chat("ben"))
    run.script(reply("ok"))
    await run.send("Check this", chat=chat, files=[mine, bens])
    tied = dict(run.store.rows("select id, message_id is not null from file"))
    assert tied == {mine: 1, bens: 0} and "Secret" not in json.dumps(run.fake.requests[0].json)


async def test_waits_for_a_file_that_is_being_read(run):
    chat = run.chat()
    id = run.data.file("", chat=chat, name="a.pdf", status="reading")

    async def wait(file_id):
        with run.store.write() as c:
            c.execute("update file set status='ready', text='FILE-WORDS', tokens=3 where id=?", (file_id,))

    run.runner._files.wait = wait
    run.script(reply("ok"))
    _, events = await run.send(chat=chat, files=[id])
    assert {"type": "reading", "name": "a.pdf"} in events
    assert "FILE-WORDS" in run.fake.requests[0].json["messages"][0]["content"]


async def test_busy(run):
    gate = asyncio.Event()
    run.script(reply("Hello", gate=gate))
    chat = run.chat()
    turn = await run.runner.send(chat, "One", [])
    assert run.runner.active(chat) is turn
    with pytest.raises(Busy):
        await run.runner.send(chat, "Two", [])
    assert len(run.messages(chat)) == 2
    gate.set()
    await run.finish(turn)


async def test_two_people_at_once(run):
    run.fake.otherwise = lambda body: reply("Hi", tokens=(len(body["messages"][-1]["content"]), 1))
    results = await asyncio.gather(run.send("a" * 7), run.send("b" * 9, chat=run.chat("ben")))
    assert [r["status"] for r, _ in results] == ["done", "done"]
    assert {tuple(r) for r in run.store.rows("select user_id, tokens_in from spend where model='opus-5.5'")} == {
        ("ann", 7), ("ben", 9)}


async def test_recover(run):
    chat = run.chat()
    run.data.say(chat, "user", "Hi")
    run.data.say(chat, "assistant", "Hel", status="streaming")
    assert run.runner.recover() == 1 and run.messages(chat)[1] == ("assistant", "Hel", "cut_off")


async def test_vault_drops_mid_reply(run):
    gate = asyncio.Event()
    run.script(reply("Dear Professor Lee", gate=gate))
    turn = await run.runner.send(run.chat(), "Hi", [])
    async for _, event in turn.events():
        if event["type"] == "text":
            break
    marker = run.store.data / ".puffgpt"
    marker.unlink()
    run.clock.now += 5
    gate.set()
    async with asyncio.timeout(10):
        events = [e async for _, e in turn.events()]
    assert said(events) == "Dear Professor Lee" and events[-1]["status"] == "done"
    assert events.count({"type": "notice", "text": "Vault is disconnected"}) == 1
    marker.touch()
    run.store.reopen()
    run.runner.flush()
    row = run.row(turn)
    assert (row["text"], row["status"], row["tokens_out"]) == ("Dear Professor Lee", "done", 5)
    assert run.store.rows("select count(*) from spend where model='opus-5.5'")[0][0] == 1


async def test_other_models_history(run):
    chat = run.chat(web=1, model="gemini-4-argon")
    run.script(tool("elwha"), reply("It fell [1]."), reply("Yes"))
    await run.send(chat=chat)
    with run.store.write() as c:
        c.execute("update chat set model='gpt-6.2-sol' where id=?", (chat,))
    await run.send("Sure?", chat=chat)
    last = run.fake.requests[2].json
    assert last["model"] == "gpt-6.2-sol"
    assert [m["role"] for m in last["messages"]] == ["system", "user", "assistant", "user"]
    assert "tool_calls" not in json.dumps(last["messages"])


async def test_first_message_names_the_chat(run):
    chat = run.chat(title="")
    run.script(reply("ok"), reply("ok"))
    _, events = await run.send("Please help me write about river ecology", chat=chat)
    title = lambda: run.store.rows("select title from chat where id=?", (chat,))[0][0]  # noqa: E731
    assert title() == "River notes" and len(run.fake.quiet_requests) == 1
    assert run.store.rows("select allowance, user_id from spend where model='mistral-medium-3.5'")[0][:] == ("tamus_hosted", "ann")
    await run.send("More", chat=chat)
    assert len(run.fake.quiet_requests) == 1


async def test_a_name_the_person_chose_is_kept(run):
    chat = run.chat(title="")
    run.script(reply("ok"))

    def rename(body):
        with run.store.write() as c:
            c.execute("update chat set title='My own name' where id=?", (chat,))
        return reply("River notes")

    run.fake.quiet = rename
    await run.send(chat=chat)
    assert run.store.rows("select title from chat where id=?", (chat,))[0][0] == "My own name"


async def test_without_a_title_model_the_first_words_serve(run):
    chat = run.chat(title="")
    run.fake.quiet = lambda body: error(400, "no")
    run.script(reply("ok"))
    await run.send("Please help me write a long letter about river ecology to my committee", chat=chat)
    assert run.store.rows("select title from chat where id=?", (chat,))[0][0] == "Please help me write a long letter…"


async def test_older_messages_are_summarised_first(run):
    chat = run.chat()
    for n in range(10):
        run.data.say(chat, "user", f"Q{n}")
        run.data.say(chat, "assistant", f"A{n} " + "word " * 8_000)
    asked = []

    async def summarise(chat_id, upto):
        asked.append(upto)
        with run.store.write() as c:
            c.execute("insert into summary values(?,?,'SUMMARY-TEXT')", (chat_id, upto))

    run.runner.summarise = summarise
    run.script(reply("ok"))
    _, events = await run.send(chat=chat)
    assert {"type": "notice", "text": "Shortening the older part of this chat"} in events
    assert len(asked) == 1 and "SUMMARY-TEXT" in run.fake.requests[0].json["messages"][0]["content"]


async def test_read_whole(run):
    chat = run.chat()
    text = "".join(f"Paragraph {n} of the report.\n\n" for n in range(10_000))
    file = run.data.file(text, chat=chat, name="report.txt")
    parts = -(-len(text) // 120_000)
    run.fake.otherwise = lambda body: reply(f"NOTE for {len(body['messages'][-1]['content'])}", tokens=(30_000, 100))
    turn = await run.runner.read_whole(chat, file, "What are the aims?")
    row, events = await run.finish(turn)
    sent = [r.json["messages"][-1]["content"] for r in run.fake.requests]
    assert len(sent) == parts + 1 and all("What are the aims?" in s for s in sent)
    assert all(any(f"Paragraph {n} of" in s for s in sent[:-1]) for n in range(10_000))
    assert sent[-1].count("NOTE for") == parts and row["status"] == "done"
    assert [e["text"] for e in events if e["type"] == "notice"] == [f"Reading part {n + 1} of {parts}" for n in range(parts)]
    assert run.messages(chat)[0][1] == "What are the aims?"
    assert row["cost"] == pytest.approx((30_000 * 4 + 100 * 20) / 1e6 * (parts + 1))


async def test_whole_cost(run):
    await run.runner.catalog.refresh()
    file = run.data.file("x" * 480_000)
    assert 0.5 < run.runner.whole_cost(file, "opus-5.5") < 1.2
    assert run.runner.whole_cost(file, "mistral-medium-3.5") < 0.2


async def test_ask(run):
    run.fake.quiet = lambda body: reply("quiet words", think=1)
    assert await run.runner.ask("ann", run.runner.cheapest(), "Say something") == "quiet words"
    assert run.fake.quiet_requests[0].json["messages"] == [{"role": "user", "content": "Say something"}]
    assert run.runner.cheapest() == "mistral-medium-3.5"


async def test_an_effort_the_model_lacks_becomes_low(run):
    run.fake.quiet = None
    run.script(reply("ok"))
    await run.send(chat=run.chat(model="mistral-medium-3.5", effort="medium", title="T"))
    assert run.fake.requests[0].json["reasoning_effort"] == "none"


async def test_the_log_holds_no_message_text(run, caplog):
    caplog.set_level("INFO")
    run.script(error(400, "Invalid input: 'my private river letter'"))
    await run.send("my private river letter")
    run.script(error(429, "Daily usage limit reached"), reply("ok"))
    await run.send("my private river letter")
    run.script(*[error(403, "Strange trouble with 'my private river letter' again")] * 2)
    await run.send("my private river letter")
    run.script(error200("My private river letter: daily limit reached"), reply("🚫 **Error**: my private river letter"), reply("ok"))
    await run.send("my private river letter")
    assert "private" not in caplog.text and "river" not in caplog.text
    assert "Daily usage limit reached" in caplog.text and "sk-" not in caplog.text


async def test_the_log_holds_no_words_that_were_searched_for(run, caplog):
    caplog.set_level("INFO")
    run.search.down = "LangSearch is not answering."
    run.script(tool("salmon habitat"), error(403, "Strange trouble near 'salmon habitat'"), reply("ok"))
    row, _ = await run.send("Look it up", chat=run.chat(web=1))
    assert row["status"] == "done" and "trouble" in caplog.text
    assert "salmon" not in caplog.text and "habitat" not in caplog.text
