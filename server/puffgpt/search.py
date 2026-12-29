"""Searches the web through LangSearch and keeps only the parts that matter."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from .retrieval import Retrieval, split

log = logging.getLogger(__name__)

ADDRESS = "https://api.langsearch.com/v1/web-search"
PER_SECOND = 5
MOST_CHARACTERS = 3000  # per result
LONGEST_WAIT = 10
FRESHNESS = ["noLimit", "oneDay", "oneWeek", "oneMonth", "oneYear"]
GAP = "\n…\n"

WEB_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Search the web for current or specific facts. Returns numbered sources to cite as [1], [2].",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to look for, in plain words. No private details."},
                "freshness": {"type": "string", "enum": FRESHNESS, "description": "How recent the pages must be."},
            },
            "required": ["query"],
        },
    },
}


@dataclass
class Page:
    n: int
    title: str
    url: str
    site: str
    text: str


class SearchDown(Exception):
    """str() is the message to show."""


DID_NOT_ANSWER = "Web search did not answer."
LIMIT_REACHED = "Web search has reached its limit for now."
NO_KEY = "Web search needs a LangSearch key."


def _site(url: object) -> str | None:
    """The site's name, or None for anything that is not an ordinary web link."""
    try:
        parts = urlsplit(url) if isinstance(url, str) else None
        host = parts.hostname if parts and parts.scheme in ("http", "https") else None
    except ValueError:
        return None
    return host.removeprefix("www.") if host else None


def _words(result: dict) -> str:
    text = (result.get("text") or result.get("snippet") or "").strip()
    extra = [h for h in result.get("highlights") or [] if isinstance(h, str) and h.strip() not in text]
    return "\n".join([*extra, text]).strip()


class WebSearch:
    def __init__(
        self, key: str | None, http: httpx.AsyncClient, retrieval: Retrieval,
        clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable] = asyncio.sleep,
    ) -> None:
        self._key = key
        self._http = http
        self._retrieval = retrieval
        self._clock = clock
        self._sleep = sleep
        self._started: deque[float] = deque(maxlen=PER_SECOND)
        self._turn = asyncio.Lock()

    async def _my_turn(self) -> None:
        async with self._turn:
            if len(self._started) == PER_SECOND and (early := self._started[0] + 1 - self._clock()) > 0:
                await self._sleep(early)
            self._started.append(self._clock())

    async def _ask(self, body: dict) -> list[dict]:
        for last in (False, True):
            await self._my_turn()
            try:
                answer = await self._http.post(
                    ADDRESS, json=body, headers={"Authorization": f"Bearer {self._key}"}, timeout=20)
            except httpx.HTTPError as error:
                log.warning("LangSearch: %s", type(error).__name__)
                wait, reason = 1.0, DID_NOT_ANSWER
            else:
                if answer.status_code == 200:
                    try:
                        found = answer.json()["data"]["webPages"]["value"]
                        return [r for r in found if isinstance(r, dict)]
                    except (ValueError, KeyError, TypeError):
                        log.warning("LangSearch: a reply in an unknown shape")
                        raise SearchDown(DID_NOT_ANSWER) from None
                log.warning("LangSearch: error %s", answer.status_code)
                if answer.status_code == 429:
                    said = answer.headers.get("retry-after", "")
                    wait, reason = float(said) if said.isdigit() else 1.0, LIMIT_REACHED
                elif answer.status_code >= 500:
                    wait, reason = 1.0, DID_NOT_ANSWER
                else:
                    raise SearchDown(DID_NOT_ANSWER)
            if last or wait > LONGEST_WAIT:
                raise SearchDown(reason)
            await self._sleep(wait)
        raise AssertionError

    async def search(
        self, query: str, count: int, *, budget: int, freshness: str = "noLimit", seen: dict[str, int] | None = None,
    ) -> list[Page]:
        """`seen` holds the number of every link used so far in this reply, and is added to."""
        if not self._key:
            raise SearchDown(NO_KEY)
        seen = {} if seen is None else seen
        results: dict[str, dict] = {}
        for result in await self._ask({
            "query": query.strip()[:400],
            "count": count,
            "freshness": freshness if freshness in FRESHNESS else "noLimit",
            "contents": {"text": {"maxCharacters": MOST_CHARACTERS}, "highlights": True},
        }):
            if _site(result.get("url")) and _words(result):
                results.setdefault(result["url"], result)

        pieces = [(url, n, part) for url, result in results.items()
                  for n, part in enumerate(split(_words(result), size=300, overlap=0))]
        kept = await asyncio.to_thread(self._retrieval.rank, query, [part + GAP for _, _, part in pieces], budget)
        chosen: dict[str, list[tuple[int, str]]] = {}
        for i in sorted(kept):
            url, n, part = pieces[i]
            chosen.setdefault(url, []).append((n, part))

        pages = []
        for url, parts in chosen.items():
            text, before = "", None
            for n, part in parts:
                text += part if before is None else ("\n" if n == before + 1 else GAP) + part
                before = n
            number = seen.setdefault(url, max(seen.values(), default=0) + 1)
            pages.append(Page(number, (results[url].get("name") or "").strip() or _site(url), url, _site(url), text))
        return sorted(pages, key=lambda p: p.n)
