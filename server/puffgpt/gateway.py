"""Talks to TAMU and turns its many kinds of error into six."""

from __future__ import annotations

import json
import math
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum, auto

import httpx

from .config import ApiKey, Model, scrub

TIMEOUT = httpx.Timeout(150, connect=15)
HOLD = 160  # characters to look at before showing a reply that starts like an error

_SPENT = re.compile(
    r"budget has been exceeded|daily\b.*\b(?:limit|quota)|(?:limit|quota)\b.*\bdaily|allowance|usage limit"
    r"|payment required|insufficient\s+(?:\w+\s+)?(?:credit|balance|funds|quota)",
    re.S,
)
# These errors may repeat the person's own words, so only an exact phrase says that a key is spent
_REQUEST_CODES = (400, 404, 413, 422)
_SURELY_SPENT = re.compile(r"budget has been exceeded|daily\b.{0,20}\blimit (?:reached|exceeded)")
_BRIEF = re.compile(r"rate limit|per minute")
_TOO_LONG = re.compile(r"context (?:length|window)|prompt is too long|too many tokens")
_INNER_CODE = re.compile(r"error code:?\s*(\d{3})|\b(\d{3}) (?:client|server) error")
_BANNER = re.compile(
    r"^\s*🚫\s*(?:\*\*[^*]{0,80}(?:error|exceeded|limit|denied|unavailable|expired)|(?:network )?error\b)"
    r"|^\s*[^.\n]{0,40}error\b.{0,80}occurred while communicating"
    r"|^\s*[^.\n]{0,40}error occurred while communicating",
    re.I | re.S,
)
_STARTS = ("🚫", "error", "an error", "network error")


def _hold(text: str) -> bool:
    """True while the start of a reply could still turn out to be one of TAMU's error messages."""
    start = text.lstrip().lower()
    if len(start) >= HOLD:
        return bool(_BANNER.match(text))
    return any(s.startswith(start) or start.startswith(s) for s in _STARTS)


class Failure(StrEnum):
    ALLOWANCE = auto()  # this key's daily credit is gone
    RATE = auto()  # too fast, wait a little
    BAD_KEY = auto()
    REQUEST = auto()  # the request itself is wrong, another key will not help
    TRANSIENT = auto()  # try again
    UNKNOWN = auto()


class GatewayError(Exception):
    def __init__(
        self, failure: Failure, message: str, status: int = 0, retry_after: float | None = None,
        ran_out: bool = False, tokens_in: int = 0, tokens_out: int = 0,
    ) -> None:
        self.failure = failure
        self.message = scrub(message)[:500]
        self.status = status
        self.retry_after = retry_after
        self.ran_out = ran_out  # all the output room went on thinking
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        super().__init__(self.message)


@dataclass
class ModelInfo:
    price_in: float  # dollars per million tokens
    price_out: float
    context: int
    max_output: int
    allowance: str


@dataclass
class Text:
    text: str


@dataclass
class Thinking:
    size: int = 0


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str
    extra: dict | None = None  # Gemini needs this back exactly as it came


@dataclass
class Done:
    finish: str
    tokens_in: int
    tokens_out: int
    calls: list[ToolCall] = field(default_factory=list)


def classify(status: int, text: str) -> Failure:
    words = text.lower()
    inner = _INNER_CODE.search(words) if status == 200 else None  # an error dressed as a reply
    code = int(inner[1] or inner[2]) if inner else status
    if code in _REQUEST_CODES:
        spent = brief = False
        if _SURELY_SPENT.search(words):
            return Failure.ALLOWANCE
    else:
        # Providers say "quota" for their own brief limits, with a 429. Resting every key for that would help nobody.
        spent = bool(_SPENT.search(words)) or ("quota" in words and code != 429)
        brief = bool(_BRIEF.search(words)) or ("minute" in words and (spent or "quota" in words))
    if brief:
        return Failure.RATE
    if spent or status == 402:
        return Failure.ALLOWANCE
    if _TOO_LONG.search(words):
        return Failure.REQUEST
    if status == 200:
        if inner:
            # a 401 in here can be TAMU's own login to a provider, so do not reject the key for it
            return Failure.UNKNOWN if code in (200, 401) else classify(code, "")
        return Failure.TRANSIENT if "network error" in words else Failure.UNKNOWN
    if status == 401:
        return Failure.BAD_KEY
    if status in (400, 404, 413, 422) or (status == 403 and "not found" in words):
        return Failure.REQUEST
    if status == 429:
        return Failure.RATE
    if status == 408 or status >= 500:
        return Failure.TRANSIENT
    return Failure.UNKNOWN


def _message(body: str) -> str:
    """The words of an error, whichever of TAMU's shapes it came in."""
    try:
        data = json.loads(body)
    except ValueError:
        return "" if body.lstrip().startswith("<") else body[:4000]
    if isinstance(data, dict):
        for name in ("error", "detail", "message"):
            value = data.get(name)
            if isinstance(value, dict):
                value = value.get("message") or json.dumps(value)
            if value:
                return value if isinstance(value, str) else json.dumps(value)
    return body[:4000]


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


async def _refused(response: httpx.Response) -> GatewayError:
    words = _message((await response.aread()).decode("utf-8", "replace"))
    return GatewayError(
        classify(response.status_code, words),
        words or f"TAMU answered with error {response.status_code}",
        response.status_code,
        _retry_after(response.headers.get("retry-after")),
    )


async def _events(response: httpx.Response) -> AsyncIterator[str]:
    # httpx's own line reader also splits on characters that may appear inside a reply
    rest = b""
    async for part in response.aiter_bytes():
        *lines, rest = (rest + part).split(b"\n")
        for line in lines:
            if line.startswith(b"data:"):
                yield line[5:].strip().decode("utf-8", "replace")
    if rest.startswith(b"data:"):
        yield rest[5:].strip().decode("utf-8", "replace")


class _Calls:
    def __init__(self) -> None:
        self.all: list[ToolCall] = []
        self._at: dict[int, ToolCall] = {}

    def add(self, piece: dict) -> None:
        index = piece.get("index") or 0
        call = self._at.get(index)
        if call is None or (piece.get("id") and call.id and piece["id"] != call.id):
            call = self._at[index] = ToolCall("", "", "")
            self.all.append(call)
        function = piece.get("function") or {}
        call.id = call.id or piece.get("id") or ""
        call.name = call.name or function.get("name") or ""
        call.arguments += function.get("arguments") or ""
        call.extra = piece.get("extra_content") or call.extra


class Gateway:
    def __init__(self, base_url: str, http: httpx.AsyncClient) -> None:
        self._base = base_url
        self._http = http

    @staticmethod
    def _headers(key: ApiKey) -> dict[str, str]:
        return {"Authorization": f"Bearer {key.secret}"}

    async def models(self, key: ApiKey) -> dict[str, ModelInfo]:
        try:
            response = await self._http.get(
                f"{self._base}/openai/models", headers=self._headers(key), timeout=30)
        except httpx.HTTPError as error:
            raise GatewayError(Failure.TRANSIENT, f"Could not reach TAMU ({type(error).__name__})") from error
        if response.status_code != 200:
            raise await _refused(response)
        found = {}
        for item in response.json().get("data", []):
            price, top = item.get("pricing") or {}, item.get("top_provider") or {}
            found[item["id"]] = ModelInfo(
                price_in=float(price.get("prompt") or 0) * 1e6,
                price_out=float(price.get("completion") or 0) * 1e6,
                context=int(item.get("context_length") or top.get("context_length") or 0),
                max_output=int(top.get("max_completion_tokens") or 0),
                allowance=item.get("quota") or "cloud",
            )
        return found

    async def stream(
        self, key: ApiKey, model: Model, effort: str, messages: list[dict],
        tools: list[dict] | None, max_tokens: int | None = None,
    ) -> AsyncIterator[Text | Thinking | Done]:
        body = {
            "model": model.gateway_id,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "reasoning_effort": model.efforts[effort],
            "max_tokens": max_tokens or model.max_tokens[effort],
        }
        if tools:
            body["tools"] = tools

        held, shown, thought = "", 0, 0
        finish, usage, ended = "", None, False
        calls = _Calls()

        def used() -> tuple[int, int]:
            if usage:
                sent = int(usage.get("prompt_tokens") or 0)
                made = int(usage.get("completion_tokens") or 0)
                # some models leave thinking out of completion_tokens but not out of the total
                return sent, max(made, int(usage.get("total_tokens") or 0) - sent)
            return sum(len(m.get("content") or "") for m in messages) // 4, (shown + len(held) + thought) // 4

        def broken(failure: Failure, words: str, status: int = 200, ran_out: bool = False) -> GatewayError:
            sent, made = used()
            return GatewayError(failure, words, status, ran_out=ran_out, tokens_in=sent, tokens_out=made)

        try:
            async with self._http.stream(
                "POST", f"{self._base}/openai/chat/completions",
                headers=self._headers(key), json=body, timeout=TIMEOUT,
            ) as response:
                kind = response.headers.get("content-type", "")
                if response.status_code != 200 or "event-stream" not in kind:
                    raise await _refused(response)
                async for data in _events(response):
                    if data == "[DONE]":
                        ended = True
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        continue
                    if "choices" not in chunk and (chunk.get("error") or chunk.get("detail")):
                        words = _message(data)
                        inner = chunk["error"].get("code") if isinstance(chunk.get("error"), dict) else None
                        status = int(inner) if str(inner).isdigit() else 200
                        raise broken(classify(status, words), words, status)
                    usage = chunk.get("usage") or usage
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        finish = choice.get("finish_reason") or finish
                        thinking = delta.get("reasoning_content") or delta.get("reasoning")
                        if thinking:
                            thought += len(str(thinking))
                            yield Thinking(len(str(thinking)))
                        for piece in delta.get("tool_calls") or []:
                            calls.add(piece)
                        if not delta.get("content"):
                            continue
                        held += delta["content"]
                        if not shown and _hold(held):
                            continue
                        text, held = held, ""
                        shown += len(text)
                        yield Text(text)
        except httpx.HTTPError as error:
            raise broken(Failure.TRANSIENT, f"The connection to TAMU broke ({type(error).__name__})", 0) from error

        if _BANNER.match(held):
            raise broken(classify(200, held), held)
        if not ended and not finish:
            raise broken(Failure.TRANSIENT, "The reply stopped before it was finished")
        if held.strip():
            shown += len(held)
            yield Text(held)
            held = ""
        if finish == "length":
            calls.all.clear()  # a call that was cut short cannot be used
        if not shown and not calls.all:
            if finish == "content_filter":
                raise broken(Failure.REQUEST, "The model's provider blocked this reply")
            raise broken(Failure.TRANSIENT, "The model sent an empty reply", ran_out=finish == "length")
        yield Done("tool_calls" if calls.all else finish or "stop", *used(), calls.all)
