"""A stand-in for TAMU. It plays back a list of replies and records what it was sent.

It is an httpx transport, not a web app, because httpx's in-process app transport
waits for the whole body and would hide every streaming bug.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx

MODELS = {
    "claude-opus-5-5": (4.0, 20.0, "cloud", 1_000_000),
    "claude-sonnet-5-5": (2.0, 10.0, "cloud", 1_000_000),
    "gpt-6.2-sol": (2.2, 11.0, "cloud", 1_050_000),
    "gpt-6.3-astra": (8.8, 44.0, "cloud", 1_050_000),
    "gemini-4-neon": (3.3, 16.5, "cloud", 1_048_576),
    "gemini-4-carbon": (4.4, 22.0, "cloud", 1_048_576),
    "gemini-4-argon": (4.4, 22.0, "cloud", 1_048_576),
    "gemini-4-hydrogen": (1.65, 8.25, "cloud", 1_048_576),
    "mistralai/Mistral-Medium-3.5-128B": (0.6, 2.4, "tamus_hosted", 262_144),
}


@dataclass
class Seen:
    path: str
    key: int
    json: dict
    closed_early: bool = False


@dataclass
class Reply:
    status: int = 200
    chunks: list[dict] = field(default_factory=list)
    body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    finished: bool = True
    gate: asyncio.Event | None = None  # when set, waits here before the last chunk
    pause: float = 0  # seconds between chunks


def _delta(finish: str | None = None, **delta) -> dict:
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def _usage(tokens: tuple[int, int] | None) -> list[dict]:
    if tokens is None:
        return []
    return [{"choices": [], "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]}}]


def reply(text: str, tokens=(10, 5), finish="stop", think=0, gate=None) -> Reply:
    chunks = [_delta(reasoning_content="hmm") for _ in range(think)]
    chunks += [_delta(content=text[i : i + 4]) for i in range(0, len(text), 4)]
    return Reply(chunks=[*chunks, _delta(finish), *_usage(tokens)], gate=gate)


def tool(query: str, extra: dict | None = None, text: str = "", tokens=(10, 5), calls: int = 1) -> Reply:
    chunks = [_delta(content=text)] if text else []
    arguments = json.dumps({"query": query})
    for n in range(calls):
        first = {"index": n, "id": f"call_{n}", "function": {"name": "web_search", "arguments": ""}}
        if extra:
            first["extra_content"] = extra
        chunks.append(_delta(tool_calls=[first]))
        third = len(arguments) // 3 + 1
        for i in range(0, len(arguments), third):
            piece = {"index": n, "function": {"arguments": arguments[i : i + third]}}
            chunks.append(_delta(tool_calls=[piece]))
    return Reply(chunks=[*chunks, _delta("tool_calls"), *_usage(tokens)])


def error(status: int, text: str, retry_after: str | None = None) -> Reply:
    headers = {"Retry-After": retry_after} if retry_after else {}
    return Reply(status=status, body=json.dumps({"detail": text}), headers=headers)


def error200(text: str) -> Reply:
    return Reply(body=json.dumps({"error": {"message": text}}))


def banner(text: str) -> Reply:
    return reply(text)


def empty(finish: str = "stop") -> Reply:
    return Reply(chunks=[_delta(reasoning_content="hmm"), _delta(finish), *_usage((10, 5))])


def cut_after(text: str) -> Reply:
    return Reply(chunks=[_delta(content=text)], finished=False)


class _Body(httpx.AsyncByteStream):
    def __init__(self, item: Reply, seen: Seen) -> None:
        self._item, self._seen, self._ended = item, seen, False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        item = self._item
        for n, chunk in enumerate(item.chunks):
            if item.gate and n == len(item.chunks) - 2:
                await item.gate.wait()
            await asyncio.sleep(item.pause)
            yield f"data: {json.dumps(chunk)}\n\n".encode()
        self._ended = True
        if item.finished:
            yield b"data: [DONE]\n\n"

    async def aclose(self) -> None:
        self._seen.closed_early = not self._ended


class FakeGateway(httpx.AsyncBaseTransport):
    def __init__(self, script: list[Reply] | None = None) -> None:
        self.script = list(script or [])
        self.requests: list[Seen] = []
        self.otherwise: Callable[[dict], Reply] | None = None  # used once the script runs out
        self.quiet: Callable[[dict], Reply] | None = None  # answers Mistral, kept apart from the script
        self.quiet_requests: list[Seen] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/openai/models":
            data = [
                {
                    "id": name, "quota": quota, "kind": "chat", "context_length": context,
                    "top_provider": {"context_length": context, "max_completion_tokens": 32_768},
                    "pricing": {"prompt": f"{i / 1e6:.9f}", "completion": f"{o / 1e6:.9f}"},
                }
                for name, (i, o, quota, context) in MODELS.items()
            ]
            return httpx.Response(200, json={"data": data})
        body = json.loads(await request.aread())
        number = int(request.headers["authorization"].rsplit("-", 1)[1])
        seen = Seen(request.url.path, number, body)
        aside = self.quiet is not None and body["model"].startswith("mistral")
        (self.quiet_requests if aside else self.requests).append(seen)
        if aside:
            item = self.quiet(body)
        elif self.script:
            item = self.script.pop(0)
        elif self.otherwise:
            item = self.otherwise(body)
        else:
            raise AssertionError("the fake gateway got a request it has no reply for")
        if item.body is not None:
            headers = {"content-type": "application/json", **item.headers}
            return httpx.Response(item.status, text=item.body, headers=headers)
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=_Body(item, seen)
        )
