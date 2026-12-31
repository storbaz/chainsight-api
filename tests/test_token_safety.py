import os

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.main import app
from app.middleware import direct_limit
from app.services import market_service as market
from app.services import security_service as security

ADDRESS = "0x" + "a" * 40
CLEAN = {"is_honeypot": "0", "buy_tax": "0", "sell_tax": "0", "is_open_source": "1"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def clean():
    security.cache.clear()
    direct_limit._calls.clear()
    yield
    security.cache.clear()
    direct_limit._calls.clear()


@pytest.fixture
def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def check(monkeypatch, data):
    def answer(_request):
        return httpx.Response(200, json={"result": {ADDRESS: data}})

    monkeypatch.setattr(security, "http_client", AsyncClient(transport=httpx.MockTransport(answer)))
    security.cache.clear()
    return await security.security_service.check_honeypot(ADDRESS)


@pytest.mark.anyio
@pytest.mark.parametrize("data,verdict", [
    (CLEAN, "SAFE"),
    ({**CLEAN, "is_proxy": "1"}, "SAFE"),
    ({"is_open_source": "0"}, "UNKNOWN"),
    ({**CLEAN, "sell_tax": ""}, "UNKNOWN"),
    ({k: v for k, v in CLEAN.items() if k != "is_honeypot"}, "UNKNOWN"),
    ({**CLEAN, "is_open_source": "0"}, "UNKNOWN"),
    ({**CLEAN, "hidden_owner": "1", "is_proxy": "1"}, "LOW RISK"),
    ({**CLEAN, "is_honeypot": "1"}, "DANGER"),
    ({**CLEAN, "cannot_sell_all": "1"}, "DANGER"),
    ({**CLEAN, "sell_tax": "0.99"}, "DANGER"),
    ({"is_honeypot": "1"}, "DANGER"),
])
async def test_verdict(monkeypatch, data, verdict):
    assert (await check(monkeypatch, data))["verdict"].split(" - ")[0] == verdict


@pytest.mark.anyio
async def test_what_goplus_does_not_know_is_null(monkeypatch):
    result = await check(monkeypatch, {"is_open_source": "0"})
    assert result["is_honeypot"] is None
    assert result["token_data"]["sell_tax"] is None and result["token_data"]["hidden_owner"] is None
    audit = await security.security_service.get_token_security(ADDRESS)
    assert audit["is_honeypot"] is None and audit["sell_tax"] is None


@pytest.mark.anyio
async def test_the_bot_only_ticks_safe_tokens(monkeypatch):
    pytest.importorskip("telegram")
    monkeypatch.setitem(os.environ, "TELEGRAM_TOKEN", "1:test")
    from integrations.telegram_bot import honeypot_report

    assert "✅" in "\n".join(honeypot_report(ADDRESS, await check(monkeypatch, CLEAN)))
    for data in ({"is_open_source": "0"}, {**CLEAN, "sell_tax": "0.99"}):
        assert "✅" not in "\n".join(honeypot_report(ADDRESS, await check(monkeypatch, data)))
    assert "Sell tax: 99.0%" in honeypot_report(ADDRESS, await check(monkeypatch, {**CLEAN, "sell_tax": "0.99"}))
    assert "✅" not in "\n".join(honeypot_report(ADDRESS, {}))


@pytest.mark.anyio
async def test_direct_calls_are_limited_but_not_rapidapi(client, monkeypatch):
    monkeypatch.setattr(settings, "RAPIDAPI_PROXY_SECRET", "secreto")
    monkeypatch.setattr(settings, "DIRECT_LIMIT_PER_MINUTE", 100)
    monkeypatch.setattr(settings, "DIRECT_LIMIT_PER_DAY", 3)

    async def call(ip="203.0.113.1", path="/v1/market/chain/none/tokens", **headers):
        return await client.get(path, headers={"CF-Connecting-IP": ip, "Origin": "https://web.example", **headers})

    assert [(await call()).status_code for _ in range(4)] == [400, 400, 400, 429]
    blocked = await call(**{"X-RapidAPI-Proxy-Secret": "otro"})
    assert blocked.status_code == 429 and "access-control-allow-origin" in blocked.headers
    assert (await call(**{"X-RapidAPI-Proxy-Secret": "secreto"})).status_code == 400
    assert (await call(ip="203.0.113.2")).status_code == 400
    assert (await call(path="/ping")).status_code == 200
    assert [(await call(ip=f"2001:db8::{i}")).status_code for i in range(1, 5)] == [400, 400, 400, 429]

    monkeypatch.setattr(settings, "RAPIDAPI_PROXY_SECRET", "")
    assert (await call()).status_code == 400


@pytest.mark.anyio
async def test_callers_cannot_fill_the_memory(client):
    for i in range(1200):
        market.MarketService._save(f"bulk_{i}", [])
        market.MarketService._save(f"bulk_x{i}", [i])
    assert len(market.stale_cache) == 500
    market.stale_cache.clear()
    market.cache.clear()
    for params in ({"ids": "a" * 3001}, {"ids": "a", "currency": "x" * 11}):
        assert (await client.get("/v1/market/coins", params=params)).status_code == 422
    assert (await client.get("/v1/market/coins", params={"ids": ",".join(["a"] * 101)})).status_code == 400
    assert (await client.get("/v1/market/search", params={"query": "a" * 101})).status_code == 422
