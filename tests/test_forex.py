from datetime import date, timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.services import forex_service as forex_module

PATH = "/v1/forex"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture(autouse=True)
def ecb(monkeypatch):
    """Every currency is worth one more unit per euro each day, up to today."""
    class FakeClient:
        async def get(self, url, params):
            start = date.fromisoformat(url.rsplit("/", 1)[1].removesuffix(".."))
            symbols = params["symbols"].split(",")
            days = (date.today() - start).days
            rates = {str(start + timedelta(days=i)): {s: 1000.0 + i for s in symbols} for i in range(days + 1)}
            status = 404 if "ZZZ" in symbols else 200
            return type("R", (), {
                "status_code": status, "raise_for_status": lambda s: None, "json": lambda s: {"rates": rates},
            })()

    monkeypatch.setattr(forex_module, "cache", {})
    monkeypatch.setattr(forex_module, "http_client", FakeClient())


@pytest.mark.anyio
async def test_pairs_have_rate_and_change(client):
    body = (await client.get(f"{PATH}/pairs")).json()
    pairs = {p["pair"]: p for p in body["pairs"]}
    assert set(pairs) == set(forex_module.MAJOR_FOREX)
    assert (pairs["EUR/USD"]["rate"], pairs["EUR/USD"]["previous_close"], pairs["EUR/USD"]["change_24h"]) == (1010, 1009, 0.1)
    assert (pairs["GBP/JPY"]["rate"], pairs["GBP/JPY"]["change_24h"]) == (1, 0)
    assert body["date"] == str(date.today())


@pytest.mark.anyio
@pytest.mark.parametrize("range_, count", [("1d", 2), ("5d", 5), ("1mo", 32), ("5y", 1827)])
async def test_history_covers_the_range(client, range_, count):
    body = (await client.get(f"{PATH}/history", params={"symbol": "eurusd", "range": range_})).json()
    assert body["symbol"] == "EUR/USD"
    assert body["candles_count"] == len(body["candles"]) == count
    summary = body["summary"]
    assert body["candles"][-1]["close"] == summary["current"] == summary["high"] == summary["52w_high"]
    assert summary["52w_low"] == summary["current"] - 365


@pytest.mark.anyio
async def test_monthly_history_keeps_the_last_rate_of_each_month(client):
    params = {"symbol": "EUR/USD", "range": "1y", "interval": "1mo"}
    days = [date.fromisoformat(c["date"]) for c in (await client.get(f"{PATH}/history", params=params)).json()["candles"]]
    assert len(days) in (12, 13)
    assert all((d + timedelta(days=1)).day == 1 for d in days[:-1])


@pytest.mark.anyio
@pytest.mark.parametrize("params", [
    {"symbol": "AAPL"}, {"symbol": "GC=F"}, {"symbol": "EUR/EUR"}, {"symbol": "EUR/ZZZ"},
    {"symbol": "EUR/USD", "range": "10y"}, {"symbol": "EUR/USD", "interval": "1m"},
])
async def test_unsupported_history_is_rejected(client, params):
    assert (await client.get(f"{PATH}/history", params=params)).status_code == 400


@pytest.mark.anyio
async def test_sp500_correlation_is_rejected(client):
    resp = await client.get("/v1/market/correlation", params={"ids": "bitcoin,s&p500"})
    assert resp.status_code == 400
