from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import market_service as market_module
from app.services.alpha_service import alpha_service, cache as alpha_cache
from app.services.market_service import CREDIT, MarketService

COINS = [
    ("90", "BTC", "Bitcoin", "bitcoin", 1, "100"),
    ("80", "ETH", "Ethereum", "ethereum", 2, "10"),
    ("58", "XRP", "XRP", "ripple", 3, "2"),
    ("2710", "BNB", "Binance Coin", "binance-coin", 4, "5"),
    ("64907", "JUP", "Jupiter", "jupiter", 1230, "0.0001"),
]


def quote(coin, currency):
    number, symbol, name, slug, rank, price = coin
    c = {
        "id": number, "symbol": symbol, "name": name, "nameid": slug, "rank": rank,
        "price_usd": price, "market_cap_usd": "1000", "volume_24h_usd": "500",
        "percent_change_24h": "1.5", "percent_change_7d": None,
        "circulating_supply": "7", "total_supply": "7", "max_supply": None,
    }
    if currency:
        c |= {"price": str(float(price) / 2), "market_cap": "500", "volume_24h": "250"}
    return c


def coinlore(path, params):
    meta = {"synced_at": "2026-12-27T08:25:02Z"}
    currency = params.get("currency")
    if currency == "xyz":
        return 400, {"error": {"code": "invalid_parameter"}}
    if path == "assets":
        return 200, {"data": [dict(id=c[0], symbol=c[1], name=c[2], nameid=c[3], rank=c[4]) for c in COINS]}
    if path == "tickers":
        return 200, {"data": [quote(c, currency) for c in COINS] if params["start"] == 0 else [], "meta": meta}
    if path == "ticker":
        wanted = params["id"].split(",")
        return 200, {"data": [quote(c, currency) for c in COINS if c[0] in wanted], "meta": meta}
    if path == "coin/info":
        return 200, {"data": {"ath": "126.5", "ath_date": "2025-10-06T00:00:00Z"}}
    if path == "performance":
        return 200, {"returns": {"30d": -17.9}, "ath_drawdown_pct": -60.5}
    if path == "coin/ohlcv":
        return 200, {"data": [
            {"time": f"{date(2026, 12, 26) - timedelta(days=n)}T00:00:00Z", "close": str(26 + n), "volume": "1"}
            for n in range(params["limit"])
        ]}
    if path == "global":
        return 200, {"data": {
            "coins_count": 15045, "active_markets": 23247, "total_mcap": "1784.5", "total_volume": "39.3",
            "btc_d": "55.6", "eth_d": "10.9", "mcap_change": "0.25",
        }}
    if path == "movers":
        return 200, {"data": {"winners": [quote(c, None) | {"price_btc": "0.5"} for c in COINS[1:3]], "losers": []}}
    if path == "search":
        return 200, {"data": [{"id": "90", "symbol": "BTC", "name": "Bitcoin", "nameid": "bitcoin", "rank": 1}]}
    raise AssertionError(path)


def clear_caches():
    for c in (market_module.cache, market_module.quotes_cache, market_module.daily_cache,
              market_module.directory_cache, market_module.stale_cache, alpha_cache):
        c.clear()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def requests(monkeypatch):
    """Replace CoinLore, without waiting between requests, and record what is asked for."""
    made = []

    class FakeClient:
        async def get(self, url, params=None, **kwargs):
            if url.startswith("https://api.frankfurter.dev/v1/"):
                currency = params["symbols"]
                rates = {"2026-12-10": 0.5, "2026-12-24": 0.25}
                return httpx.Response(
                    404 if currency == "GEL" else 200,
                    json={"rates": {day: {currency: rate} for day, rate in rates.items()}},
                    request=httpx.Request("GET", url),
                )
            assert url.startswith("https://api.coinlore.net/api/v2/"), url
            path = url.removeprefix("https://api.coinlore.net/api/v2/").strip("/")
            made.append(path)
            status, body = coinlore(path, params or {})
            return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    clear_caches()
    monkeypatch.setattr(market_module, "http_client", FakeClient())
    monkeypatch.setattr(market_module, "SECONDS_PER_REQUEST", 0)
    yield made
    clear_caches()


@pytest.fixture
def service(requests):
    return MarketService()


@pytest.mark.anyio
async def test_bulk_accepts_known_ids_and_keeps_order(service, requests):
    ids = ["ripple", "bitcoin", "binancecoin", "eth", "btc-bitcoin", "xrp-xrp", "unknown"]
    data = await service.get_coins_bulk(ids, "eur")
    assert [(c["id"], c["current_price"]) for c in data] == [
        ("ripple", 1), ("bitcoin", 50), ("binancecoin", 2.5), ("eth", 5), ("btc-bitcoin", 50), ("xrp-xrp", 1),
    ]
    assert requests == ["assets", "ticker"]


@pytest.mark.anyio
async def test_low_ranked_symbols_are_not_guessed(service):
    assert await service.get_coins_bulk(["jup", "jupiter-exchange-solana"]) == []


@pytest.mark.anyio
async def test_quotes_are_reused_between_endpoints(service, requests):
    await service.get_top_coins(3)
    await service.get_top_coins(2)
    await service.compare_coins("bitcoin", "ethereum")
    assert requests == ["tickers", "assets"]


@pytest.mark.anyio
async def test_compare_keeps_requested_order(service):
    result = await service.compare_coins("ethereum", "bitcoin")
    assert (result["coin1"]["id"], result["coin2"]["id"]) == ("ethereum", "bitcoin")
    assert result["comparison"]["price_ratio"] == 0.1
    assert "error" in await service.compare_coins("bitcoin", "unknown")


@pytest.mark.anyio
async def test_detail(service):
    detail = await service.get_coin_detail("bitcoin")
    assert (detail["id"], detail["current_price"], detail["ath"]) == ("bitcoin", 100, 126.5)
    assert detail["price_change_percentage_30d"] == -17.9
    assert (await service.get_coin_detail("bitcoin", "eur"))["ath"] is None
    assert (await service.get_coin_detail("unknown"))["error"] == "not_found"


@pytest.mark.anyio
async def test_history_runs_from_oldest_to_the_current_price(service):
    history = await service.get_price_history("bitcoin", 3)
    assert [p["price"] for p in history["prices"]] == [28, 27, 26, 100]
    assert history["currency"] == "usd"
    timestamps = [p["timestamp"] for p in history["prices"]]
    assert timestamps[0] == 1798070400


@pytest.mark.anyio
async def test_history_is_converted_with_the_rate_of_each_day(service):
    history = await service.get_price_history("bitcoin", 3, "EUR")
    # Closes of 24, 25 and 26 December: 28, 27 and 26 dollars; the last price comes in euros.
    assert [p["price"] for p in history["prices"]] == [7, 6.75, 6.5, 50]
    assert history["currency"] == "eur"
    assert "European Central Bank" in history["exchange_rates"]
    longer = await service.get_price_history("bitcoin", 5, "eur")
    assert [p["price"] for p in longer["prices"]][:2] == [15, 14.5]


@pytest.mark.anyio
async def test_trending_in_another_currency(service):
    usd, eur = await service.get_trending(), await service.get_trending("EUR")
    assert [c["current_price"] for c in usd["trending"]] == [10, 2]
    assert [c["current_price"] for c in eur["trending"]] == [5, 1]
    assert eur["currency"] == "eur"


def test_every_response_credits_coinlore(requests):
    def credited(record):
        return CREDIT.items() <= record.items()

    client = TestClient(app)

    def get(path):
        response = client.get(path)
        assert response.status_code == 200, path
        return response.json()

    for path in ("top", "coins?ids=bitcoin,ethereum", "search?query=bitcoin", "chain/ethereum/tokens"):
        data = get(f"/v1/market/{path}")
        assert all(credited(c) for c in data), path
        assert data or path.startswith("chain"), path
    for path in ("coin/bitcoin", "global", "history?coin_id=bitcoin", "correlation?ids=bitcoin,ethereum&days=7"):
        assert credited(get(f"/v1/market/{path}")), path
    trending = get("/v1/market/trending")["trending"]
    assert [(c["id"], c["score"]) for c in trending] == [("ethereum", 0), ("ripple", 1)]
    assert all(credited(c) for c in trending)
    compared = get("/v1/market/compare?coin1=bitcoin&coin2=ethereum")
    assert credited(compared["coin1"]) and credited(compared["coin2"])
    assert credited(get("/v1/signals/momentum?coin_id=bitcoin&days=30"))
    signals = get("/v1/signals/whale-accumulation")["signals"]
    anomalies = get("/v1/signals/volume-anomaly")["anomalies"]
    assert signals and all(credited(s) for s in signals)
    assert anomalies and all(credited(a) for a in anomalies)


def test_widgets_and_docs_credit_coinlore(requests):
    client = TestClient(app)
    for path in ("/widget.js", "/widget", "/dashboard", "/openapi.json"):
        assert "https://www.coinlore.com" in client.get(path).text, path


def test_unsupported_currency_is_explained(requests):
    client = TestClient(app)
    for path in ("top?", "coin/bitcoin?", "coins?ids=bitcoin&", "compare?coin1=bitcoin&coin2=ethereum&", "trending?",
                 "history?coin_id=bitcoin&"):
        assert client.get(f"/v1/market/{path}currency=xyz").status_code == 400, path
    # Known to CoinLore but without a daily European Central Bank rate.
    assert client.get("/v1/market/history?coin_id=bitcoin&currency=gel").status_code == 400


@pytest.mark.anyio
async def test_old_data_is_kept_when_coinlore_is_busy(service, monkeypatch):
    before = await service.get_top_coins(5)

    class BusyClient:
        calls = 0

        async def get(self, url, params=None, **kwargs):
            BusyClient.calls += 1
            return httpx.Response(429, request=httpx.Request("GET", url))

    monkeypatch.setattr(market_module, "http_client", BusyClient())
    market_module.cache.clear()
    market_module.quotes_cache.clear()
    assert await service.get_top_coins(5) == before
    assert BusyClient.calls == 2
    assert await service.get_coins_bulk(["bitcoin"]) == []
    assert await service.search_coins("bitc") == []
    assert await service.get_global_data() == {}
    assert await service.get_trending() == {"trending": []}
    assert (await service.get_coin_detail("bitcoin"))["error"] == "unavailable"


@pytest.mark.anyio
async def test_requests_are_spaced_after_a_burst(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(market_module.time, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(market_module.asyncio, "sleep", fake_sleep)
    svc = MarketService()
    for _ in range(7):
        await svc._wait_for_slot()
    assert waits == [1.0, 2.0]
