import json
from pathlib import Path

import httpx
import pytest
from fake_gateway import FakeGateway, banner, cut_after, empty, error, error200, reply, tool

from puffgpt.config import ApiKey, load_models
from puffgpt.gateway import Done, Failure, Gateway, GatewayError, Text, Thinking, classify

F = Failure
MODELS = load_models(Path(__file__).parents[1] / "models.toml")
OPUS, MISTRAL = MODELS["opus-5.5"], MODELS["mistral-medium-3.5"]
KEY = ApiKey(10, "sk-fake-10")
ASK = [{"role": "user", "content": "Say hello to the river"}]


async def play(*script, model=OPUS, effort="high", messages=ASK, tools=None, **more):
    fake = FakeGateway(list(script))
    async with httpx.AsyncClient(transport=fake) as http:
        gateway = Gateway("https://gateway.example", http)
        events = [e async for e in gateway.stream(KEY, model, effort, messages, tools, **more)]
    return fake, events


def text_of(events):
    return "".join(e.text for e in events if isinstance(e, Text))


@pytest.mark.parametrize("status,text,want", [
    (200, "Budget has been exceeded! Max budget: 10.0", F.ALLOWANCE),
    (400, "Budget has been exceeded", F.ALLOWANCE),
    (429, "Daily usage limit reached", F.ALLOWANCE),
    (402, "Payment required", F.ALLOWANCE),
    (402, "", F.ALLOWANCE),
    (403, "insufficient credit", F.ALLOWANCE),
    (403, "insufficient quota", F.ALLOWANCE),
    (429, "Daily quota exceeded", F.ALLOWANCE),
    (429, "Resource has been exhausted (e.g. check quota).", F.RATE),  # Google, and brief
    (429, "You exceeded your current quota", F.RATE),
    (403, "insufficient permissions", F.UNKNOWN),
    (429, "Rate Limit Reached", F.RATE),
    (429, "Tokens per minute limit reached for quota", F.RATE),
    (429, "slow down", F.RATE),
    (401, "Your session has expired or the token is invalid", F.BAD_KEY),
    (400, "max_tokens must be greater than thinking.budget_tokens", F.REQUEST),
    (400, "maximum context length exceeded", F.REQUEST),
    (400, "Invalid input: 'my daily travel allowance has a yearly limit, and a quota'", F.REQUEST),  # it repeats the message
    (400, "Daily usage limit reached", F.ALLOWANCE),
    (200, "Error code: 429 - You exceeded your current quota", F.RATE),
    (403, "Model not found", F.REQUEST),
    (404, "", F.REQUEST),
    (413, "", F.REQUEST),
    (500, "", F.TRANSIENT),
    (524, "", F.TRANSIENT),
    (403, "something new", F.UNKNOWN),
    (200, "🚫 **Network Error** the server said: 400 Client Error: Bad Request", F.REQUEST),
    (200, "🚫 **Error** Error Code: 503", F.TRANSIENT),
    (200, "🚫 **Network Error**", F.TRANSIENT),
])
def test_classify(status, text, want):
    assert classify(status, text) is want


async def test_request_shape():
    fake, events = await play(reply("Hello river", tokens=(12, 3)))
    seen = fake.requests[0]
    body = seen.json
    assert (body["stream"], body["stream_options"], body["reasoning_effort"], body["max_tokens"]) == (
        True, {"include_usage": True}, "high", 32000)
    assert (body["model"], body["messages"]) == ("claude-opus-5-5", ASK)
    assert not {"temperature", "top_p", "tools"} & set(body)
    assert (seen.path, seen.key) == ("/openai/chat/completions", 10)
    assert text_of(events) == "Hello river"
    assert events[-1] == Done("stop", 12, 3, [])


async def test_mistral_low_sends_none():
    fake, _ = await play(reply("ok"), model=MISTRAL, effort="low")
    assert (fake.requests[0].json["reasoning_effort"], fake.requests[0].json["max_tokens"]) == ("none", 12000)


async def test_bigger_limit_can_be_asked_for():
    fake, _ = await play(reply("ok"), max_tokens=32768)
    assert fake.requests[0].json["max_tokens"] == 32768


async def test_thinking_is_reported_before_text():
    _, events = await play(reply("ok", think=3))
    assert isinstance(events[0], Thinking) and text_of(events) == "ok"


@pytest.mark.parametrize("bad,failure", [
    (banner("🚫 **Network Error** please try later"), F.TRANSIENT),
    (banner("🚫 **Error** Budget has been exceeded"), F.ALLOWANCE),
    (error200("Budget has been exceeded"), F.ALLOWANCE),
    (banner("An error occurred while communicating with the provider: 503 Server Error"), F.TRANSIENT),
    (empty("length"), F.TRANSIENT),
    (empty("stop"), F.TRANSIENT),
    (error(429, "Rate Limit Reached", retry_after="7"), F.RATE),
])
async def test_failures_never_show_text(bad, failure):
    fake = FakeGateway([bad])
    shown = []
    async with httpx.AsyncClient(transport=fake) as http:
        with pytest.raises(GatewayError) as caught:
            async for event in Gateway("https://g.example", http).stream(KEY, OPUS, "low", ASK, None):
                shown.append(event)
    assert caught.value.failure is failure
    assert not [e for e in shown if isinstance(e, Text)]
    assert caught.value.ran_out is (bad.body is None and bad.chunks[1]["choices"][0]["finish_reason"] == "length")
    assert caught.value.retry_after == (7.0 if failure is F.RATE else None)


@pytest.mark.parametrize("words", [
    "🚫 means no entry",
    "🚫 **No entry** is what this sign says. " * 8,
    "Error 404 means the page is missing.",
    "An",
])
async def test_a_reply_may_start_like_an_error(words):
    _, events = await play(reply(words))
    assert text_of(events) == words


async def test_cut_connection_is_an_error_after_the_text():
    fake = FakeGateway([cut_after("Dear Prof")])
    shown = []
    async with httpx.AsyncClient(transport=fake) as http:
        with pytest.raises(GatewayError) as caught:
            async for event in Gateway("https://g.example", http).stream(KEY, OPUS, "low", ASK, None):
                shown.append(event)
    assert text_of(shown) == "Dear Prof" and caught.value.failure is F.TRANSIENT


async def test_tool_call_keeps_extra():
    extra = {"google": {"thought_signature": "abc"}}
    _, events = await play(tool("nitrogen runoff", extra=extra), tools=[{"type": "function"}])
    done = events[-1]
    assert done.finish == "tool_calls" and len(done.calls) == 1
    call = done.calls[0]
    assert (call.id, call.name, json.loads(call.arguments), call.extra) == (
        "call_0", "web_search", {"query": "nitrogen runoff"}, extra)


async def test_two_tool_calls_stay_apart():
    _, events = await play(tool("salmon", calls=2), tools=[{"type": "function"}])
    assert [(c.id, json.loads(c.arguments)["query"]) for c in events[-1].calls] == [
        ("call_0", "salmon"), ("call_1", "salmon")]


async def test_missing_usage_is_estimated():
    _, events = await play(reply("x" * 40, tokens=None), messages=[{"role": "user", "content": "y" * 400}])
    assert (events[-1].tokens_in, events[-1].tokens_out) == (100, 10)


async def test_error_text_is_scrubbed():
    with pytest.raises(GatewayError) as caught:
        await play(error(500, "upstream refused sk-0a1b2c3d4e5f60718293"))
    assert "0a1b2c" not in str(caught.value) and "[key]" in str(caught.value)


async def test_no_connection_is_transient():
    def refuse(_):
        raise httpx.ConnectError("no route")

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as http:
        with pytest.raises(GatewayError) as caught:
            async for _ in Gateway("https://g.example", http).stream(KEY, OPUS, "low", ASK, None):
                pass
    assert caught.value.failure is F.TRANSIENT


async def test_model_list():
    async with httpx.AsyncClient(transport=FakeGateway()) as http:
        info = await Gateway("https://g.example", http).models(KEY)
    opus, mistral = info["claude-opus-5-5"], info["mistralai/Mistral-Medium-3.5-128B"]
    assert (round(opus.price_in, 6), round(opus.price_out, 6), opus.allowance) == (4.0, 20.0, "cloud")
    assert (mistral.context, mistral.max_output, mistral.allowance) == (262_144, 32_768, "tamus_hosted")


def raw(*lines: str) -> httpx.MockTransport:
    body = "".join(f"data: {line}\n\n" for line in lines).encode()
    return httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body))


async def play_raw(*lines):
    async with httpx.AsyncClient(transport=raw(*lines)) as http:
        return [e async for e in Gateway("https://g.example", http).stream(KEY, OPUS, "low", ASK, None)]


async def test_unusual_line_breaks_inside_a_word_survive():
    # U+2028 and U+0085 count as line ends for Python's splitlines, but not for event streams
    odd = "one\u2028two\u0085three"
    chunk = json.dumps({"choices": [{"delta": {"content": odd}, "finish_reason": "stop"}]}, ensure_ascii=False)
    assert text_of(await play_raw(chunk, "[DONE]")) == odd


async def test_error_in_the_middle_of_a_stream():
    start = json.dumps({"choices": [{"delta": {"content": "Dear"}}]})
    with pytest.raises(GatewayError) as caught:
        await play_raw(start, json.dumps({"error": {"message": "Rate Limit Reached", "code": 429}}))
    assert caught.value.failure is F.RATE


async def test_tool_calls_that_share_an_index_stay_apart():
    def piece(id, query):
        call = {"index": 0, "id": id, "function": {"name": "web_search", "arguments": json.dumps({"query": query})}}
        return json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]})

    end = json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    done = (await play_raw(piece("a", "salmon"), piece("b", "trout"), end, "[DONE]"))[-1]
    assert done.finish == "tool_calls"
    assert [(c.id, json.loads(c.arguments)["query"]) for c in done.calls] == [("a", "salmon"), ("b", "trout")]


async def test_a_wasted_call_still_says_what_it_used():
    with pytest.raises(GatewayError) as caught:
        await play(empty("length"))
    assert (caught.value.tokens_in, caught.value.tokens_out) == (10, 5)


async def test_a_web_page_error_is_not_searched_for_words():
    page = "<html><body>Error 524. Daily limit pages explain this. Wait a minute.</body></html>"
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(524, text=page))) as http:
        with pytest.raises(GatewayError) as caught:
            async for _ in Gateway("https://g.example", http).stream(KEY, OPUS, "low", ASK, None):
                pass
    assert caught.value.failure is F.TRANSIENT and "<" not in str(caught.value)
