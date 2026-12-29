import json

import httpx
import pytest
from fake_embedder import FakeEmbedder

from puffgpt.files import count_tokens
from puffgpt.retrieval import Retrieval
from puffgpt.search import WEB_SEARCH_TOOL, SearchDown, WebSearch


class Web:
    """Stands in for LangSearch, in the reply shape its documentation shows."""

    def __init__(self):
        self.sent, self.auth, self.at, self.replies = [], [], [], []
        self.pages = [page(n) for n in range(1, 4)]
        self.now, self.slept = 1000.0, []

    def __call__(self, request):
        assert (request.method, str(request.url)) == ("POST", "https://api.langsearch.com/v1/web-search")
        self.sent.append(json.loads(request.content))
        self.auth.append(request.headers["authorization"])
        self.at.append(self.now)
        if self.replies:
            return self.replies.pop(0)
        return httpx.Response(200, json={
            "code": 200, "log_id": "x", "msg": None, "usage": {"input_tokens": 5, "output_tokens": 15},
            "data": {"_type": "SearchResponse", "webPages": {"value": self.pages}}})

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def page(n, text=None, url=None, **more):
    return {"id": f"result-{n}", "name": f"Page {n}", "url": url or f"https://www.river{n}.org/a", "displayUrl": None,
            "text": f"Salmon return to river {n}." if text is None else text, "highlights": [], "datePublished": None, **more}


@pytest.fixture
def web():
    return Web()


@pytest.fixture
async def make(store, web):
    async with httpx.AsyncClient(transport=httpx.MockTransport(web)) as http:
        yield lambda key="ls-fake": WebSearch(
            key, http, Retrieval(store, FakeEmbedder()), clock=lambda: web.now, sleep=web.sleep)


@pytest.fixture
def ws(make):
    return make()


async def test_body(ws, web):
    await ws.search("salmon", 50, budget=1000)
    assert web.sent == [{"query": "salmon", "count": 50, "freshness": "noLimit",
                         "contents": {"text": {"maxCharacters": 3000}, "highlights": True}}]
    assert web.auth == ["Bearer ls-fake"]


async def test_what_comes_back(ws):
    pages = await ws.search("salmon", 10, budget=1000)
    assert [(p.n, p.title, p.url, p.site, p.text) for p in pages][0] == (
        1, "Page 1", "https://www.river1.org/a", "river1.org", "Salmon return to river 1.")


async def test_numbering_continues(ws, web):
    seen = {}
    assert [p.n for p in await ws.search("salmon", 10, budget=1000, seen=seen)] == [1, 2, 3]
    web.pages = [page(4), page(2), page(5)]
    assert {p.url: p.n for p in await ws.search("salmon", 10, budget=1000, seen=seen)} == {
        "https://www.river4.org/a": 4, "https://www.river2.org/a": 2, "https://www.river5.org/a": 5}


async def test_budget(ws, web):
    web.pages = [page(n, text=f"Paragraph about salmon in river {n}. " * 80) for n in range(50)]
    pages = await ws.search("salmon", 50, budget=4000)
    assert 2000 < sum(count_tokens(p.text) for p in pages) <= 4000
    assert all(p.text for p in pages) and [p.n for p in pages] == list(range(1, len(pages) + 1))


async def test_the_best_parts_of_a_page_are_kept(ws, web):
    filler = "The weather was mild and the picnic went well. " * 30
    web.pages = [page(1, text=f"{filler}\n\nThe dam at Elwha was removed in 2014.\n\n{filler}"), page(2, text=filler)]
    pages = await ws.search("When was the Elwha dam removed?", 10, budget=400)
    assert "removed in 2014" in pages[0].text


async def test_highlights_are_used_when_there_is_no_text(ws, web):
    web.pages = [page(1, text="", highlights=["Salmon came back.", "Dams fell."]),
                 {"url": "https://a.org/", "snippet": "A salmon snippet."}, page(3, text="")]
    pages = await ws.search("salmon", 10, budget=1000)
    assert {(p.title, p.text) for p in pages} == {
        ("Page 1", "Salmon came back.\nDams fell."), ("a.org", "A salmon snippet.")}


async def test_retry_after(ws, web):
    web.replies = [httpx.Response(429, headers={"Retry-After": "2"}, json={"code": 429, "message": "slow"})]
    assert await ws.search("salmon", 10, budget=1000)
    assert web.slept == [2] and len(web.sent) == 2
    web.replies = [httpx.Response(429, headers={"Retry-After": "2"})] * 2
    with pytest.raises(SearchDown, match="^Web search has reached its limit for now.$"):
        await ws.search("salmon", 10, budget=1000)
    assert len(web.sent) == 4


async def test_a_long_wait_is_not_waited_for(ws, web):
    web.replies = [httpx.Response(429, headers={"Retry-After": "7200"})]
    with pytest.raises(SearchDown):
        await ws.search("salmon", 10, budget=1000)
    assert web.slept == []


async def test_five_per_second(ws, web):
    for _ in range(6):
        await ws.search("salmon", 10, budget=1000)
    assert web.at[4] == web.at[0] and web.at[5] >= web.at[0] + 1


@pytest.mark.parametrize("reply", [
    httpx.Response(500, text="oops"), httpx.Response(401, json={"message": "bad key ls-fake"}),
    httpx.Response(200, text="<html>"), httpx.Response(200, json={"code": 500, "data": None})])
async def test_when_it_is_broken(ws, web, reply):
    web.replies = [reply] * 2
    with pytest.raises(SearchDown, match="^Web search did not answer.$"):
        await ws.search("salmon", 10, budget=1000)


async def test_no_connection(store):
    def refuse(_):
        raise httpx.ConnectError("no route")

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as http:
        with pytest.raises(SearchDown):
            await WebSearch("k", http, Retrieval(store, FakeEmbedder())).search("a", 10, budget=100)


async def test_nothing_found(ws, web):
    web.pages = []
    assert await ws.search("salmon", 10, budget=1000) == []


async def test_no_key(make, web):
    with pytest.raises(SearchDown, match="^Web search needs a LangSearch key.$"):
        await make(None).search("salmon", 10, budget=1000)
    assert web.sent == []


async def test_only_http_links(ws, web):
    web.pages = [page(1, url="javascript:alert(1)"), page(2), page(3, url="data:text/html,x"), page(4, url=None) | {"url": None}]
    assert [p.url for p in await ws.search("salmon", 10, budget=1000)] == ["https://www.river2.org/a"]


def test_tool():
    f = WEB_SEARCH_TOOL["function"]
    assert (WEB_SEARCH_TOOL["type"], f["name"], f["parameters"]["required"]) == ("function", "web_search", ["query"])
    assert f["parameters"]["properties"]["freshness"]["enum"] == ["noLimit", "oneDay", "oneWeek", "oneMonth", "oneYear"]


async def test_an_unknown_freshness_is_ignored(ws, web):
    await ws.search("salmon", 10, budget=1000, freshness="lastTuesday")
    await ws.search("salmon", 10, budget=1000, freshness="oneWeek")
    assert [s["freshness"] for s in web.sent] == ["noLimit", "oneWeek"]
