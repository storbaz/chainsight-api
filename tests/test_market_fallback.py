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
async def test_coinlore_covers_everything_when_the_others_are_rate_limited(monkeypatch):
    market_module.cache.clear()
    market_module.stale_cache.clear()
    btc = {
        "id": "90", "symbol": "BTC", "name": "Bitcoin", "nameid": "bitcoin", "rank": 1,
        "price_usd": "100.5", "market_cap_usd": "2010", "volume_24h_usd": "7",
        "percent_change_24h": "1.5", "percent_change_7d": "-2", "total_supply": "20", "max_supply": "",
    }
    doge = {**btc, "id": "2", "symbol": "DOGE", "name": "Dogecoin", "nameid": "dogecoin", "rank": 3791, "market_cap_usd": "9"}
    stats = {
        "coins_count": 9, "total_mcap": "2010", "total_volume": "7",
        "btc_d": "54.4", "eth_d": "10.7", "mcap_change": "4.7",
    }

    class FakeClient:
        async def get(self, url, params=None):
            request = httpx.Request("GET", url)
            if "coinlore" not in url:
                return httpx.Response(429, request=request)
            if "global" in url:
                return httpx.Response(200, json={"data": stats}, request=request)
            return httpx.Response(200, json={"data": [btc] if params.get("start") == 0 else [doge] if params.get("id") == 2 else []}, request=request)

    monkeypatch.setattr(market_module, "http_client", FakeClient())
    svc = MarketService()
    assert (await svc.get_top_coins(5))[0]["current_price"] == 100.5
    assert (await svc.get_coins_bulk(["bitcoin"]))[0]["market_cap"] == 2010
    detail = await svc.get_coin_detail("bitcoin")
    assert (detail["current_price"], detail["circulating_supply"]) == (100.5, 20)
    assert (await svc.get_coins_bulk(["dogecoin"]))[0]["market_cap_rank"] == 2
    assert (await svc.search_coins("bitc"))[0]["symbol"] == "BTC"
    assert (await svc.get_global_data())["total_market_cap"] == {"usd": 2010}
    assert (await svc.get_coin_detail("nope"))["error"] == "not_found"
    market_module.cache.clear()
    market_module.stale_cache.clear()
