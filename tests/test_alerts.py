import os
import time

import pytest
from httpx import ASGITransport, AsyncClient, ConnectError
from sqlalchemy.engine import make_url

from app.config import settings
from app.main import app
from app.services import alert_service as alerts_module
from app.services import alert_store, whale_service as whales_module
from app.services.alert_service import AlertService, alert_service

PATH = "/v1/alerts/webhook"
PUBLIC_URL = "https://8.8.8.8/hook"


def rapidapi(user, secret="proxy-test"):
    return {"X-RapidAPI-Proxy-Secret": secret, "X-RapidAPI-User": user}


ALICE, BOB = rapidapi("alice"), rapidapi("bob")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
async def database(anyio_backend, monkeypatch, tmp_path):
    # Set TEST_DATABASE_URL to run these tests against a disposable Postgres.
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{(tmp_path / 'a.db').as_posix()}"
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    monkeypatch.setattr(settings, "RAPIDAPI_PROXY_SECRET", "proxy-test")
    monkeypatch.setattr(alert_service, "_store", None)
    async with alert_service.store._engine.begin() as conn:
        await conn.run_sync(alert_store.metadata.drop_all)


@pytest.fixture
def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
def hooks(monkeypatch):
    class FakeClient:
        sent, status, down = [], 200, False

        async def post(self, url, json, timeout):
            if self.down:
                raise ConnectError("down")
            self.sent.append((url, json["transaction"]["hash"]))
            return type("R", (), {"status_code": self.status})()

    fake = FakeClient()
    fake.sent = []
    monkeypatch.setattr(alerts_module, "http_client", fake)
    return fake


@pytest.fixture
def feed(monkeypatch):
    txs = {}

    async def get_whale_transactions(chain, min_value, limit):
        return txs.get(chain, [{"message": "No whale transactions found"}])

    monkeypatch.setattr(whales_module.whale_service, "get_whale_transactions", get_whale_transactions)
    return txs


def tx(hash_, value=500, symbol="ETH", age=-5):
    return {"hash": hash_, "value": value, "token_symbol": symbol, "timestamp": str(int(time.time()) - age)}


async def create(client, headers=ALICE, **body):
    resp = await client.post(PATH, json={"webhook_url": PUBLIC_URL, **body}, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.anyio
async def test_requires_rapidapi_proxy(client, monkeypatch):
    assert (await client.get(PATH)).status_code == 403
    assert (await client.get(PATH, headers=rapidapi("alice", "wrong"))).status_code == 403
    assert (await client.get(PATH, headers={"X-RapidAPI-User": "alice"})).status_code == 403
    monkeypatch.setattr(settings, "RAPIDAPI_PROXY_SECRET", "")
    assert (await client.get(PATH, headers=rapidapi("alice", ""))).status_code == 503


@pytest.mark.anyio
async def test_unavailable_without_working_database(client, monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "")
    assert (await client.get(PATH, headers=ALICE)).status_code == 503
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://u:p@127.0.0.1:1/x")
    monkeypatch.setattr(alert_service, "_store", None)
    assert (await client.get(PATH, headers=ALICE)).status_code == 503


@pytest.mark.anyio
async def test_isolated_per_user(client):
    alert = await create(client)
    url = f"{PATH}/{alert['id']}"
    assert "owner" not in alert

    assert (await client.get(PATH, headers=BOB)).json() == []
    assert (await client.delete(url, headers=BOB)).status_code == 404
    assert (await client.patch(f"{url}/toggle", headers=BOB)).status_code == 404

    assert (await client.get(PATH, headers=ALICE)).json() == [alert]
    assert (await client.patch(f"{url}/toggle", headers=ALICE)).json()["active"] is False
    assert (await client.patch(f"{url}/toggle", headers=ALICE)).json()["active"] is True
    assert (await client.delete(url, headers=ALICE)).status_code == 200
    assert (await client.get(PATH, headers=ALICE)).json() == []


@pytest.mark.anyio
async def test_limit_per_user(client, monkeypatch):
    monkeypatch.setattr(alerts_module, "MAX_ALERTS_PER_USER", 1)
    await create(client)
    assert (await client.post(PATH, json={"webhook_url": PUBLIC_URL}, headers=ALICE)).status_code == 409
    await create(client, BOB)


@pytest.mark.anyio
@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost:8000/", "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.1/", "http://[::1]/", "http://[::ffff:127.0.0.1]/", "ftp://8.8.8.8/",
    "httpfoo", "http://", "http://8.8.8.8:99999/",
])
async def test_rejects_internal_urls(client, url):
    resp = await client.post(PATH, json={"webhook_url": url}, headers=ALICE)
    assert resp.status_code == 400


@pytest.mark.anyio
@pytest.mark.parametrize("body", [{"chain": "solana"}, {"chain": "nope"}, {"alert_type": "x"}, {"threshold": 0}])
async def test_rejects_unsupported_alerts(client, body):
    resp = await client.post(PATH, json={"webhook_url": PUBLIC_URL, **body}, headers=ALICE)
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_alerts_and_deliveries_survive_restart(client, hooks, feed):
    alert = await create(client)
    feed["ethereum"] = [tx("a")]
    assert await alert_service.check_and_trigger() == 1

    restarted = AlertService()
    assert await restarted.check_and_trigger() == 0
    assert hooks.sent == [(PUBLIC_URL, "a")]
    listed = await restarted.list_alerts("alice")
    assert [(a["id"], a["trigger_count"]) for a in listed] == [(alert["id"], 1)]


@pytest.mark.anyio
async def test_only_new_matching_transactions_are_sent(client, hooks, feed):
    await create(client, threshold=100)
    await create(client, chain="bitcoin", threshold=1)
    feed["ethereum"] = [
        tx("ok"), tx("ok"), tx("small", value=99), tx("token", symbol="USDT"), tx("before-alert", age=3600),
        {**tx("unconfirmed"), "timestamp": "None"},
    ]
    feed["bitcoin"] = [tx("btc", value=2, symbol="BTC")]
    assert await alert_service.check_and_trigger() == 2
    assert sorted(h for _, h in hooks.sent) == ["btc", "ok"]
    assert await alert_service.check_and_trigger() == 0


@pytest.mark.anyio
async def test_paused_and_deleted_alerts_stop(client, hooks, feed):
    alert = await create(client)
    feed["ethereum"] = [tx("a")]
    await client.patch(f"{PATH}/{alert['id']}/toggle", headers=ALICE)
    assert await alert_service.check_and_trigger() == 0
    await client.patch(f"{PATH}/{alert['id']}/toggle", headers=ALICE)
    assert await alert_service.check_and_trigger() == 1
    await client.delete(f"{PATH}/{alert['id']}", headers=ALICE)
    feed["ethereum"] = [tx("b")]
    assert await alert_service.check_and_trigger() == 0


@pytest.mark.anyio
async def test_failed_deliveries_are_retried(client, hooks, feed):
    await create(client)
    feed["ethereum"] = [tx("a")]
    hooks.status = 500
    assert await alert_service.check_and_trigger() == 0
    hooks.status, hooks.down = 200, True
    assert await alert_service.check_and_trigger() == 0
    hooks.down = False
    assert await alert_service.check_and_trigger() == 1


@pytest.mark.anyio
async def test_url_is_rechecked_before_sending(client, hooks, feed, monkeypatch):
    await create(client)
    feed["ethereum"] = [tx("a")]

    async def now_internal(url):
        return False

    monkeypatch.setattr(alerts_module, "is_public_url", now_internal)
    assert await alert_service.check_and_trigger() == 0
    assert hooks.sent == []


@pytest.mark.anyio
async def test_bitcoin_refresh_uses_bitcoin_source(monkeypatch):
    service = whales_module.WhaleService()

    async def bitcoin(*args):
        return ["btc"]

    monkeypatch.setattr(service, "_get_bitcoin_whales", bitcoin)
    monkeypatch.setattr(whales_module, "stale_cache", {})
    await service._refresh_whales("bitcoin", {}, 1, 10, "k")
    assert whales_module.stale_cache["k"] == ["btc"]


def test_engine_accepts_hosted_postgres_urls():
    engine = alert_store._build_engine("postgresql://u:p%40ss@db.example/app?sslmode=require&channel_binding=require")
    assert engine.url.drivername == "postgresql+asyncpg"
    assert engine.url.password == "p@ss" and not engine.url.query
    assert make_url(str(engine.url)).database == "app"
