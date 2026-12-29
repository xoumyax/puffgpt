"""Chooses which key pays for a call, and remembers what each key has spent today."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .config import ApiKey
from .gateway import Failure, ModelInfo
from .store import Store

DAILY_LIMIT = 9.75  # of $10, so a reply under way does not run past the end
MINUTE_LIMIT = 90_000  # tokens; TAMU allows 100,000
RESET_DELAY = 300  # seconds after midnight UTC, in case TAMU's clock is behind
COOL = 300
RECHECK = 3600


class NoKeyReady(Exception):
    def __init__(self, ready_at: float | None) -> None:
        super().__init__("No key has credit right now")
        self.ready_at = ready_at  # None when waiting will not help


@dataclass
class KeyStatus:
    number: int
    state: str  # ready, cooling, spent or rejected
    spent: float
    until: float | None  # when it is sure to be ready again
    worth_a_try: bool = False  # TAMU called it spent over an hour ago, and may have been wrong


@dataclass
class PoolStatus:
    left: float
    total: float
    active: int | None
    keys: list[KeyStatus]
    ready_at: float | None


class KeyPool:
    def __init__(self, store: Store, keys: Sequence[ApiKey], clock: Callable[[], float] = time.time) -> None:
        self.keys = tuple(keys)
        self._store = store
        self._clock = clock
        self._recent: dict[str, deque[tuple[float, int]]] = defaultdict(deque)

    def _today(self) -> tuple[str, float]:
        """The current day, and when it ends."""  # the end is also when credit returns
        day = datetime.fromtimestamp(self._clock() - RESET_DELAY, UTC).replace(
            hour=0, minute=0, second=0, microsecond=0)
        return day.date().isoformat(), (day + timedelta(days=1)).timestamp() + RESET_DELAY

    def _look(self, allowance: str) -> list[KeyStatus]:
        now = self._clock()
        day, reset = self._today()
        spent = {r["key_id"]: r["total"] for r in self._store.rows(
            "select key_id, sum(cost) total from spend where day=? and allowance=? group by key_id",
            (day, allowance))}
        noted = {r["key_id"]: r for r in self._store.rows(
            "select key_id, state, until from key_state where allowance in (?, '*') order by allowance desc",
            (allowance,))}
        found = []
        for key in self.keys:
            used, note = spent.get(key.id, 0.0), noted.get(key.id)
            state, until, again = "ready", None, False
            if note and note["state"] == "rejected":
                state = "rejected"
            elif allowance == "cloud" and used >= DAILY_LIMIT - 1e-9:
                state, until = "spent", reset
            elif note and note["state"] == "spent" and note["until"] > reset - 86400:  # noted today
                state, until, again = "spent", reset, note["until"] <= now
            elif note and note["until"] > now:
                state, until = note["state"], note["until"]
            found.append(KeyStatus(key.number, state, used, until, again))
        return found

    def _wait(self, key: ApiKey, tokens: int) -> float:
        """Seconds until this many tokens fit in the key's minute."""
        now, recent = self._clock(), self._recent[key.id]
        while recent and recent[0][0] <= now - 60:
            recent.popleft()
        used, wait = sum(n for _, n in recent), 0.0
        for at, n in recent:
            if used + tokens <= MINUTE_LIMIT:
                break
            used -= n
            wait = at + 60 - now
        return wait  # a request too big for any minute goes once the minute is empty

    def pick(self, allowance: str, tokens: int, avoid: Collection[int] = ()) -> tuple[ApiKey, float]:
        """The key to use, and how long to wait first. With no wait, its minute is charged at once."""
        look = self._look(allowance)
        ready = [key for key, s in zip(self.keys, look, strict=True)
                 if (s.state == "ready" or s.worth_a_try) and key.number not in avoid]
        if not ready:
            raise NoKeyReady(min((s.until for s in look if s.until), default=None))
        waits = [(self._wait(key, tokens), n) for n, key in enumerate(ready)]
        wait, n = min(waits)
        if wait == 0:
            self._recent[ready[n].id].append((self._clock(), tokens))
        return ready[n], wait

    def report(self, key: ApiKey, allowance: str, failure: Failure, retry_after: float | None = None) -> None:
        now = self._clock()
        if failure is Failure.ALLOWANCE:
            self._note(key, allowance, "spent", min(now + RECHECK, self._today()[1]))
        elif failure in (Failure.RATE, Failure.UNKNOWN):
            seconds = COOL if retry_after is None else min(max(retry_after, 5), RECHECK)
            self._note(key, allowance, "cooling", now + seconds)
        elif failure is Failure.BAD_KEY:
            self._note(key, "*", "rejected", None)

    def accept(self, key: ApiKey) -> None:
        """TAMU has just accepted this key, so forget an earlier rejection."""
        with self._store.write() as c:
            c.execute("delete from key_state where key_id=? and state='rejected'", (key.id,))

    def _note(self, key: ApiKey, allowance: str, state: str, until: float | None) -> None:
        with self._store.write() as c:
            c.execute("insert or replace into key_state(key_id, allowance, state, until) values(?,?,?,?)",
                      (key.id, allowance, state, until))

    def charge(self, key: ApiKey, user_id: str, model: str, info: ModelInfo, tokens_in: int, tokens_out: int) -> float:
        now = self._clock()
        cost = (tokens_in * info.price_in + tokens_out * info.price_out) / 1e6
        with self._store.write() as c:
            c.execute(
                "insert into spend(day, key_id, user_id, allowance, model, tokens_in, tokens_out, cost, at) "
                "values(?,?,?,?,?,?,?,?,?)",
                (self._today()[0], key.id, user_id, info.allowance, model, tokens_in, tokens_out, cost, now))
            c.execute("delete from key_state where key_id=? and allowance=? and state='spent' and until<=?",
                      (key.id, info.allowance, now))  # it answered, so it has credit after all
        self._recent[key.id].append((now, tokens_out))  # what was sent was counted by pick
        return cost

    def status(self) -> PoolStatus:
        look = self._look("cloud")
        ready = [s.number for s in look if s.state == "ready"]
        return PoolStatus(
            left=sum(max(0.0, DAILY_LIMIT - s.spent) for s in look if s.state in ("ready", "cooling")),
            total=DAILY_LIMIT * sum(s.state != "rejected" for s in look),
            active=ready[0] if ready else None,
            keys=look,
            ready_at=None if ready else min((s.until for s in look if s.until), default=None),
        )
