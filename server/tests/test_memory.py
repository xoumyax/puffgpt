import json

import pytest

from puffgpt.gateway import Failure, GatewayError
from puffgpt.memory import Memory

NOW = 1_800_000_000.0


class FakeRunner:
    def __init__(self):
        self.asked, self.answer, self.error = [], '["The proposal is due 1 March"]', None

    def cheapest(self):
        return "mistral-medium-3.5"

    async def ask(self, user_id, model, prompt):
        self.asked.append((user_id, model, prompt))
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def mem(store, runner):
    return Memory(store, runner)


def talk(data, chat, messages=4, words="We must hand in the proposal by 1 March"):
    for n in range(messages):
        data.say(chat, ("user", "assistant")[n % 2], f"{words} ({n})")


def quiet_chat(data, seconds=601, messages=4, project=None, user="ann"):
    project = project or data.project(user)
    chat = data.chat(user, project, updated=NOW - seconds)
    talk(data, chat, messages)
    return project, chat


def texts(mem, project, user="ann"):
    return [r["text"] for r in mem.items(user, project)]


async def test_quiet_project_chat_is_read_once(mem, data, runner):
    runner.answer = json.dumps([f"Fact {n}" for n in range(5)])
    project, _ = quiet_chat(data)
    assert await mem.sweep(NOW) == 3 and texts(mem, project) == ["Fact 0", "Fact 1", "Fact 2"]
    user, model, prompt = runner.asked[0]
    assert (user, model) == ("ann", "mistral-medium-3.5") and "hand in the proposal" in prompt
    assert await mem.sweep(NOW) == 0 and len(runner.asked) == 1


async def test_only_new_messages_are_read(mem, data, runner, store):
    _, chat = quiet_chat(data)
    await mem.sweep(NOW)
    talk(data, chat, 4, "The budget is now 40,000 dollars")
    await mem.sweep(NOW)
    assert "40,000" in runner.asked[1][2] and "1 March (0)" not in runner.asked[1][2]
    assert "- The proposal is due 1 March" in runner.asked[1][2]  # what it already knows


@pytest.mark.parametrize("seconds,messages", [(601, 3), (599, 4)])
async def test_not_yet(mem, data, runner, seconds, messages):
    quiet_chat(data, seconds, messages)
    assert await mem.sweep(NOW) == 0 and runner.asked == []


async def test_not_while_a_reply_is_running(mem, data, runner):
    _, chat = quiet_chat(data, messages=5)
    data.say(chat, "assistant", "Hel", status="streaming")
    await mem.sweep(NOW)
    assert runner.asked == []


async def test_chat_without_project_saves_nothing(mem, data, runner):
    talk(data, data.chat(updated=NOW - 601), 6)
    assert await mem.sweep(NOW) == 0 and runner.asked == []


async def test_never_writes_general(mem, data):
    mem.add("ann", None, "Works in ecology")
    quiet_chat(data)
    await mem.sweep(NOW)
    assert texts(mem, None) == ["Works in ecology"]


async def test_facts_go_to_the_right_person_and_project(mem, data):
    anns, _ = quiet_chat(data)
    bens, _ = quiet_chat(data, user="ben")
    other = data.project()
    await mem.sweep(NOW)
    assert len(texts(mem, anns)) == len(texts(mem, bens, "ben")) == 1
    assert texts(mem, bens, "ann") == texts(mem, anns, "ben") == texts(mem, other) == []


async def test_forgotten_fact_stays_gone(mem, data, runner):
    project, _ = quiet_chat(data)
    await mem.sweep(NOW)
    mem.forget("ann", mem.items("ann", project)[0]["id"])
    assert await mem.sweep(NOW) == 0 and texts(mem, project) == []


async def test_full_replaces_oldest_automatic(mem, data):
    project, _ = quiet_chat(data)
    for n in range(49):
        mem.add("ann", project, f"Typed {n}")
    data.memory("Old automatic", project=project, automatic=1)
    await mem.sweep(NOW)
    now = texts(mem, project)
    assert len(now) == 50 and "Old automatic" not in now and "The proposal is due 1 March" in now
    assert sum(t.startswith("Typed") for t in now) == 49


async def test_full_of_typed_facts_takes_no_more(mem, data):
    project, _ = quiet_chat(data)
    for n in range(50):
        mem.add("ann", project, f"Typed {n}")
    assert await mem.sweep(NOW) == 0 and len(texts(mem, project)) == 50
    with pytest.raises(ValueError, match="You can keep 50 memories in a project. Forget one first."):
        mem.add("ann", project, "One more")


async def test_an_edited_fact_counts_as_typed(mem, data):
    project, _ = quiet_chat(data)
    await mem.sweep(NOW)
    id = mem.items("ann", project)[0]["id"]
    mem.edit("ann", id, "Due 2 March")
    row = mem.items("ann", project)[0]
    assert (row["text"], row["automatic"]) == ("Due 2 March", 0)


@pytest.mark.parametrize("answer", ["I found nothing worth keeping.", "", "[1, 2]", '{"a": 1}', "[broken", '["", " "]'])
async def test_bad_reply_is_ignored(mem, data, runner, answer):
    runner.answer = answer
    project, _ = quiet_chat(data)
    assert await mem.sweep(NOW) == 0 and texts(mem, project) == []
    await mem.sweep(NOW)
    assert len(runner.asked) == 1


async def test_a_list_inside_other_words_is_found(mem, data, runner):
    runner.answer = 'Here you go:\n```json\n["Budget is 40,000"]\n```'
    project, _ = quiet_chat(data)
    await mem.sweep(NOW)
    assert texts(mem, project) == ["Budget is 40,000"]


async def test_duplicates_are_skipped(mem, data, runner):
    project, _ = quiet_chat(data)
    first = mem.add("ann", project, "The proposal is  due 1 march.")
    assert await mem.sweep(NOW) == 0 and mem.add("ann", project, "the proposal is due 1 March") == first
    assert len(texts(mem, project)) == 1


async def test_private_numbers_are_never_kept(mem, data, runner):
    runner.answer = json.dumps(["SSN is 123-45-6789", "Card 4111 1111 1111 1111", "The password is river"])
    project, _ = quiet_chat(data)
    assert await mem.sweep(NOW) == 0 and texts(mem, project) == []


async def test_trouble_is_tried_again_later(mem, data, runner):
    runner.error = GatewayError(Failure.TRANSIENT, "busy")
    project, _ = quiet_chat(data)
    assert await mem.sweep(NOW) == 0
    assert await mem.sweep(NOW + 60) == 0 and len(runner.asked) == 1
    runner.error = None
    assert await mem.sweep(NOW + 700) == 1 and len(texts(mem, project)) == 1


def test_general_limit(mem):
    for n in range(20):
        mem.add("ann", None, f"Fact {n}")
    with pytest.raises(ValueError, match="You can keep 20 facts. Forget one first."):
        mem.add("ann", None, "One more")
    mem.add("ben", None, "Ben has his own twenty")


@pytest.mark.parametrize("text", ["", "  \n "])
def test_empty_is_refused(mem, text):
    with pytest.raises(ValueError):
        mem.add("ann", None, text)


def test_share(mem, data):
    project = data.project()
    id = mem.add("ann", project, "Writes in British English")
    copy = mem.share("ann", id)
    assert texts(mem, None) == ["Writes in British English"] and len(texts(mem, project)) == 1
    assert mem.share("ann", id) == copy and len(texts(mem, None)) == 1


def test_another_persons_memory_cannot_be_touched(mem, data):
    id = mem.add("ann", data.project(), "Ann's fact")
    for act in (lambda: mem.edit("ben", id, "changed"), lambda: mem.forget("ben", id), lambda: mem.share("ben", id)):
        with pytest.raises(KeyError):
            act()
    assert [r["text"] for r in data.store.rows("select text from memory")] == ["Ann's fact"]


async def test_summarise(mem, data, runner, store):
    chat = data.chat()
    talk(data, chat, 6)
    runner.answer = "They plan to hand in by 1 March."
    await mem.summarise(chat, 4)
    assert store.rows("select upto_seq, text from summary")[0][:] == (4, "They plan to hand in by 1 March.")
    assert "(3)" in runner.asked[0][2] and "(4)" not in runner.asked[0][2]
    runner.answer = "Newer summary."
    await mem.summarise(chat, 6)
    prompt = runner.asked[1][2]
    assert "They plan to hand in by 1 March." in prompt and "(5)" in prompt and "(3)" not in prompt
    assert store.rows("select upto_seq, text from summary")[0][:] == (6, "Newer summary.")


async def test_an_empty_summary_is_not_saved(mem, data, runner, store):
    chat = data.chat()
    talk(data, chat, 4)
    runner.answer = ""
    await mem.summarise(chat, 4)
    assert store.rows("select * from summary") == []


async def test_long_chats_are_shortened_before_reading(mem, data, runner):
    chat = data.chat()
    talk(data, chat, 40, "river " * 5_000)
    await mem.summarise(chat, 40)
    assert len(runner.asked[0][2]) < 210_000
