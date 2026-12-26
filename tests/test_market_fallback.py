import httpx
import pytest

from app.services import market_service as market_module
from app.services.market_service import MarketService


def ticker(id_, symbol, rank, price):
    return {"id": id_, "symbol": symbol, "name": id_, "rank": rank, "quotes": {"EUR": {"price": price}}}


TICKERS = [
    ticker("btc-bitcoin", "BTC", 1, 100),
    ticker("eth-ethereum", "ETH", 2, 10),
    ticker("xrp-xrp", "XRP", 3, 2),
    ticker("bnb-binance-coin", "BNB", 4, 5),
]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def service(monkeypatch):
    market_module.cache.clear()
    market_module.stale_cache.clear()

    class FakeClient:
        async def get(self, url, params):
            assert params["quotes"] == "EUR"
            return type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: TICKERS})()

    async def coingecko_down(*args, **kwargs):
        raise Exception("Rate limited")

    monkeypatch.setattr(market_module, "http_client", FakeClient())
    svc = MarketService()
    monkeypatch.setattr(svc, "_fetch_with_retry", coingecko_down)
    yield svc
    market_module.cache.clear()
    market_module.stale_cache.clear()


@pytest.mark.anyio
async def test_bulk_fallback_resolves_coingecko_ids(service):
    ids = ["bitcoin", "ripple", "binancecoin", "eth", "unknown"]
    data = await service.get_coins_bulk(ids, "eur")
    assert [(c["id"], c["current_price"]) for c in data] == [
        ("bitcoin", 100), ("ripple", 2), ("binancecoin", 5), ("eth", 10),
    ]


@pytest.mark.anyio
async def test_compare_fallback(service):
    result = await service.compare_coins("ethereum", "bitcoin", "eur")
    assert (result["coin1"]["id"], result["coin2"]["id"]) == ("ethereum", "bitcoin")
    assert result["comparison"]["price_ratio"] == 0.1
    assert "error" in await service.compare_coins("bitcoin", "unknown", "eur")


@pytest.mark.anyio
async def test_compare_keeps_requested_order_with_coingecko(service, monkeypatch):
    async def by_market_cap(*args, **kwargs):
        return [{"id": "bitcoin", "current_price": 100}, {"id": "ethereum", "current_price": 10}]

    monkeypatch.setattr(service, "_fetch_with_retry", by_market_cap)
    result = await service.compare_coins("ethereum", "bitcoin")
    assert (result["coin1"]["id"], result["coin2"]["id"]) == ("ethereum", "bitcoin")


@pytest.mark.anyio
async def test_detail_fallback(service):
    detail = await service.get_coin_detail("bitcoin", "eur")
    assert (detail["id"], detail["symbol"], detail["current_price"]) == ("bitcoin", "BTC", 100)
    assert "error" in await service.get_coin_detail("unknown", "eur")


@pytest.mark.anyio
async def test_rate_limited_coingecko_is_left_alone_for_a_while(monkeypatch):
    calls = []

    class FakeClient:
        async def get(self, url, params):
            calls.append(url)
            return httpx.Response(429, request=httpx.Request("GET", url))

    monkeypatch.setattr(market_module, "http_client", FakeClient())
    svc = MarketService()
    for _ in range(3):
        with pytest.raises(Exception):
            await svc._fetch_with_retry("https://coingecko.example", {})
    assert len(calls) == 1


@pytest.mark.anyio
async def test_search_and_trending_survive_the_cooldown(monkeypatch):
    market_module.cache.clear()

    class FakeClient:
        async def get(self, url, params):
            if url == "https://api.coinpaprika.com/v1/search/":
                body = {"currencies": [{"id": "sol-solana", "name": "Solana", "symbol": "SOL", "rank": 7}]}
            else:
                body = {"coins": [{"item": {"id": "zcash"}}]}
            return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(market_module, "http_client", FakeClient())
    svc = MarketService()
    svc._coingecko_blocked_until = float("inf")
    assert (await svc.search_coins("solana"))[0]["id"] == "sol-solana"
    assert (await svc.get_trending())["trending"][0]["id"] == "zcash"
    market_module.cache.clear()
    market_module.stale_cache.clear()


@pytest.mark.anyio
async def test_no_data_when_every_source_is_rate_limited(monkeypatch):
    market_module.cache.clear()
    market_module.stale_cache.clear()
    hosts = set()

    class FakeClient:
        async def get(self, url, params=None):
            hosts.add(httpx.URL(url).host)
            return httpx.Response(429, request=httpx.Request("GET", url))

    monkeypatch.setattr(market_module, "http_client", FakeClient())
    svc = MarketService()
    assert await svc.get_top_coins(5) == []
    assert await svc.get_coins_bulk(["bitcoin"]) == []
    assert await svc.search_coins("bitc") == []
    assert await svc.get_global_data() == {}
    assert (await svc.get_coin_detail("bitcoin"))["error"] == "unavailable"
    assert hosts == {"api.coingecko.com", "api.coinpaprika.com"}
    market_module.cache.clear()
    market_module.stale_cache.clear()
