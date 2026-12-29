"""Work that goes on by itself: facts for projects, backups, prices, and Vault coming back."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import TYPE_CHECKING

from .config import where
from .store import VaultMissing

if TYPE_CHECKING:
    from .api import Parts

log = logging.getLogger(__name__)

UNUSED_SECONDS = 7 * 86400


async def every(seconds: float, job: Callable[[], Awaitable[None]]) -> None:
    while True:
        await asyncio.sleep(seconds)
        try:
            await job()
        except VaultMissing:
            pass  # the vault job deals with that
        except Exception as error:
            log.error("%s failed: %s at %s", job.__name__, type(error).__name__, where(error))


class Upkeep:
    def __init__(
        self, parts: Parts, say: Callable[[str], None] = print, clock: Callable[[], float] = time.time,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._parts, self._say, self._clock, self._today = parts, say, clock, today
        self._prices_read: date | None = None
        self._away = self._damaged = self._behind = False

    def jobs(self) -> list[Callable[[], Awaitable[None]]]:
        return [lambda: every(2, self.vault), lambda: every(60, self.minute), lambda: every(300, self.daily)]

    async def minute(self) -> None:
        self._parts.embedder.unload_if_idle(time.monotonic())
        await self._parts.memory.sweep(self._clock())

    async def daily(self) -> None:
        today, store = self._today(), self._parts.store
        if not store.available():
            return
        if not (store.data / "backups" / f"{today.isoformat()}.db").exists():
            await asyncio.to_thread(store.backup, today)
        with store.write() as c:  # a file was added on the home page, and then nothing was sent
            unused = c.execute("delete from chat where updated < ? and not exists (select 1 from message where chat_id=chat.id)",
                               (self._clock() - UNUSED_SECONDS,)).rowcount
        if unused:
            self._parts.files.sweep()
        if self._prices_read is None:
            self._prices_read = today  # the server reads them when it starts
        if self._prices_read != today:
            await self._parts.catalog.refresh()
            self._prices_read = today

    async def vault(self) -> None:
        """Notice when the drive goes, and pick everything up again when it returns."""
        store = self._parts.store
        if not store.available():
            if not self._away:
                self._away, self._damaged = True, False
                log.warning("Vault is disconnected")
                self._say("Vault is disconnected. Plug it back in to go on.")
            return
        if self._damaged:
            return
        if not (self._away or store.stale()):
            self._catch_up()
            return
        try:
            await asyncio.to_thread(store.reopen)
        except sqlite3.DatabaseError as error:
            if isinstance(error, sqlite3.OperationalError):
                raise  # not ready yet: try again at the next look
            self._damaged = True
            log.error("The database is damaged: %s", error)
            self._say(f"The database on Vault is damaged. Daily copies are in {store.data / 'backups'}. "
                      "Stop Puffgpt before you replace puffgpt.db with one of them.")
            return
        self._away = False
        self._catch_up()
        self._parts.files.resume()
        log.info("Vault is back")
        self._say("Vault is back.")

    def _catch_up(self) -> None:
        """Replies that could not be saved, because the drive was away or full."""
        if not self._parts.runner.behind:
            self._behind = False
            return
        try:
            self._parts.runner.flush()
        except (VaultMissing, sqlite3.Error) as error:
            if not self._behind:  # say it once
                log.warning("A reply could not be saved: %s", type(error).__name__)
            self._behind = True
