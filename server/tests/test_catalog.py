import httpx
import pytest
from fake_gateway import FakeGateway

from puffgpt.catalog import Catalog
from puffgpt.config import ApiKey
from puffgpt.gateway import Gateway, GatewayError
from puffgpt.keypool import KeyPool

KEYS = [ApiKey(n, f"sk-fake-{n}") for n in (10, 9)]


class Tamu(FakeGateway):
    refused: tuple = ()
    down = False

    async def handle_async_request(self, request):
        if self.down:
            raise httpx.ConnectError("no route")
        if int(request.headers["authorization"].rsplit("-", 1)[1]) in self.refused:
            return httpx.Response(401, json={"detail": "invalid"})
        return await super().handle_async_request(request)


@pytest.fixture
async def tamu():
    return Tamu()


@pytest.fixture
async def make(store, tamu):
    async with httpx.AsyncClient(transport=tamu) as http:
        def build():
            gateway, pool = Gateway("https://g.example", http), KeyPool(store, KEYS)
            return Catalog(store, gateway, pool), pool
        yield build


async def test_prices_are_fetched_when_first_needed(make):
    catalog, _ = make()
    assert (await catalog.info("claude-opus-5-5")).price_out == pytest.approx(20)


async def test_prices_are_remembered_when_tamu_is_down(make, tamu):
    await make()[0].refresh()
    tamu.down = True
    catalog, _ = make()
    assert (await catalog.info("claude-opus-5-5")).price_out == pytest.approx(20)
    await catalog.refresh()  # fails quietly and keeps what it had
    assert catalog.known("claude-opus-5-5")


async def test_nothing_known_and_tamu_down(make, tamu):
    tamu.down = True
    with pytest.raises(GatewayError):
        await make()[0].info("claude-opus-5-5")


async def test_refresh_checks_every_key(make, tamu):
    tamu.refused = (10,)
    catalog, pool = make()
    await catalog.refresh()
    assert [k.state for k in pool.status().keys] == ["rejected", "ready"]
    tamu.refused = ()
    await catalog.refresh()
    assert [k.state for k in pool.status().keys] == ["ready", "ready"]


async def test_an_outage_that_refuses_every_key_is_not_believed_for_good(make, tamu):
    tamu.refused = (10, 9)
    catalog, pool = make()
    await catalog.refresh()
    assert {k.state for k in pool.status().keys} == {"rejected"}
    tamu.refused = ()
    assert await catalog.info("claude-opus-5-5")
    assert {k.state for k in pool.status().keys} == {"ready"}
