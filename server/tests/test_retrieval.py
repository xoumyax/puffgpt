import pytest
from fake_embedder import FakeEmbedder

from puffgpt.files import count_tokens
from puffgpt.retrieval import Embedder, Retrieval, split

TOPICS = ["salmon", "nitrate", "willow", "gravel", "beaver", "sediment", "otter", "algae"]
SENTENCES = [
    f"Observation {n} describes {TOPICS[n % 8]} near bend {n} of the river, with a note about {TOPICS[n * 3 % 8]}."
    for n in range(400)]
LONG = "".join(
    (f"\n\n## Part {n // 80}\n\n" if n % 80 == 0 else "\n\n" if n % 7 == 0 else " ") + s
    for n, s in enumerate(SENTENCES))


def add(store, id, text, user="ann", name=None):
    with store.write() as c:
        c.execute("insert into file(id, user_id, name, sha256, bytes, kind, status, text, created) "
                  "values(?,?,?,?,1,'txt','ready',?,0)", (id, user, name or f"{id}.txt", id, text))


@pytest.fixture
def r(store):
    return Retrieval(store, FakeEmbedder())


def test_split_sizes():
    parts = split(LONG)
    assert all(0 < count_tokens(p) <= 500 for p in parts)
    assert sum(p.startswith("## Part") for p in parts) == 5 and not any("## Part" in p[3:] for p in parts)
    assert all(any(s in p for p in parts) for s in SENTENCES)


def test_split_repeats_a_little_between_passages():
    first, second = split(LONG)[:2]
    shared = next(n for n in range(len(second), 0, -1) if first.endswith(second[:n]))
    assert 0 < count_tokens(second[:shared]) <= 60


@pytest.mark.parametrize("text", ["x" * 9000, "word " * 3000, "| a | b |\n" * 900, "é" * 5000])
def test_split_text_without_sentences(text):
    parts = split(text)
    assert all(count_tokens(p) <= 500 for p in parts)
    assert sum(len(p) for p in parts) >= len(text.strip()) * 0.95


def test_split_short_or_empty():
    assert split("Just one line.") == ["Just one line."]
    assert split(" \n\n ") == []
    assert split("# Title\n\n## Aims\n\nGrow willow.") == ["# Title\n\n## Aims\n\nGrow willow."]


def test_best_stays_in_given_files(store, r):
    add(store, "A", "The heron eats fish. " * 5)
    add(store, "B", "The heron heron heron nests here. " * 5)
    found = r.best("heron", ["A"])
    assert {p.file_id for p in found} == {"A"} and found[0].name == "A.txt"
    assert r.best("heron", []) == []


def test_exact_term_is_found(store, r):
    paragraphs = [f"## Item {n}\n\n{s}" for n, s in enumerate(SENTENCES)]
    paragraphs[217] += " The award number is NSF-2231."
    add(store, "A", "\n\n".join(paragraphs))
    for query in ("NSF-2231", "What does the award NSF-2231 say about the river?"):
        found = r.best(query, ["A"])
        assert "NSF-2231" in found[0].text and len(found) == 12


@pytest.mark.parametrize("query", ['what "is" AND (this* - OR?', "", "???", "NEAR(a b)", "col:umn ^x", "the of and"])
def test_quotes_and_operators_are_safe(store, r, query):
    add(store, "A", LONG)
    assert len(r.best(query, ["A"])) <= 12


def test_a_file_is_prepared_once(store, r):
    add(store, "A", LONG)
    r.best("salmon", ["A"])
    before = r._embedder.count
    r.best("willow", ["A"])
    assert r._embedder.count == before + 1  # only the question itself


def test_index_again_replaces(store, r):
    add(store, "A", LONG)
    r.index("A")
    n = store.rows("select count(*) from passage")[0][0]
    r.index("A")
    assert store.rows("select count(*) from passage")[0][0] == n > 10


def test_rank_respects_budget(r):
    kept = r.rank("nitrate near bend 41", [s * 20 for s in SENTENCES], 12_000)
    assert 0 < sum(count_tokens(SENTENCES[n] * 20) for n in kept) <= 12_000
    assert kept[0] == 41 and len(set(kept)) == len(kept)
    assert r.rank("anything", [], 12_000) == []


def test_no_embedder_still_works(store):
    r = Retrieval(store, FakeEmbedder(broken=True))
    add(store, "A", LONG)
    assert "bend 41 " in r.best("bend 41", ["A"])[0].text
    assert r.rank("willow", ["about gravel", "about willow"], 100)[0] == 1


def test_embeddings_are_filled_in_once_the_model_works(store):
    broken = Retrieval(store, FakeEmbedder(broken=True))
    add(store, "A", LONG)
    broken.best("salmon", ["A"])
    Retrieval(store, FakeEmbedder()).best("salmon", ["A"])
    assert store.rows("select count(*) from passage where embedding is null")[0][0] == 0


@pytest.mark.slow
def test_real_embedder_finds_meaning():
    import time

    e = Embedder()
    texts = ["The committee approved the budget.", "Fish populations fell after the dam was built.", "Willow roots hold soil."]
    scores = e.embed(texts) @ e.embed(["Why are there fewer salmon in the river?"])[0]
    assert scores.argmax() == 1 and e.loaded
    e.unload_if_idle(time.monotonic() + 599)
    assert e.loaded
    started = time.monotonic()
    e.embed([p for p in split(LONG)] * 5)
    print(f"{len(split(LONG)) * 5} passages in {time.monotonic() - started:.1f} s")
    e.unload_if_idle(time.monotonic() + 601)
    assert not e.loaded


def test_a_huge_file_is_ready_in_reasonable_time(store, r, monkeypatch):
    monkeypatch.setattr("puffgpt.retrieval.MOST_EMBEDDED", 5)
    add(store, "A", LONG)
    r.best("salmon", ["A"])
    assert r._embedder.count == 5 + 1  # the start of the file, and the question
    r.best("salmon", ["A"])
    assert r._embedder.count == 5 + 2
    assert "bend 399 " in r.best("bend 399", ["A"])[0].text  # the rest is still found by its words
