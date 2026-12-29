"""Prices and limits from TAMU's model list, and which keys TAMU accepts."""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict

from .gateway import Failure, Gateway, GatewayError, ModelInfo
from .keypool import KeyPool
from .store import Store


class Catalog:
    def __init__(self, store: Store, gateway: Gateway, pool: KeyPool) -> None:
        self._store, self._gateway, self._pool = store, gateway, pool
        saved = store.rows("select value from setting where user_id='' and name='models'")
        self._known = {id: ModelInfo(**info) for id, info in json.loads(saved[0]["value"]).items()} if saved else {}

    def known(self, gateway_id: str) -> ModelInfo | None:
        return self._known.get(gateway_id)

    async def info(self, gateway_id: str) -> ModelInfo:
        if gateway_id not in self._known:
            await self.refresh()
        if gateway_id not in self._known:
            raise GatewayError(Failure.TRANSIENT, "TAMU's model list is not available")
        return self._known[gateway_id]

    async def refresh(self) -> None:
        """Ask with every key: at start, once a day, and when something is missing."""
        answers = await asyncio.gather(*map(self._gateway.models, self._pool.keys), return_exceptions=True)
        found: dict[str, ModelInfo] = {}
        for key, answer in zip(self._pool.keys, answers, strict=True):
            if isinstance(answer, dict):
                self._pool.accept(key)
                found |= answer
            elif isinstance(answer, GatewayError):
                if answer.failure is Failure.BAD_KEY:
                    self._pool.report(key, "cloud", Failure.BAD_KEY)
            else:
                raise answer
        if found:
            self._known = found
            with self._store.write() as c:
                c.execute("insert or replace into setting(user_id, name, value) values('', 'models', ?)",
                          (json.dumps({id: asdict(info) for id, info in found.items()}),))
