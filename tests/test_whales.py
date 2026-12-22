import re
import time

import httpx
import pytest

from app.services import whale_service as whales_module
from app.services.chains import ALERT_CHAINS, CHAINS, WHALE_ADDRESSES
from app.services.whale_service import WhaleService

WALLET = {"address": "wallet", "label": "Binance"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(whales_module, "cache", {})
    monkeypatch.setattr(whales_module, "stale_cache", {})
    monkeypatch.setattr(whales_module, "EXPLORER_INTERVAL", 0)


@pytest.fixture
def explorer(monkeypatch):
    class FakeClient:
        def __init__(self):
            self.calls, self.txs = [], []

        async def get(self, url, params=None, **kwargs):
            self.calls.append((url, params))
            txs = self.txs
            return type("R", (), {"raise_for_status": lambda s: None, "json": lambda s: {"result": txs}})()

    fake = FakeClient()
    monkeypatch.setattr(whales_module, "http_client", fake)
    return fake


def evm_tx(hash_, ether, age=60, **extra):
    return {"hash": hash_, "value": str(int(ether * 1e18)), "timeStamp": str(int(time.time()) - age), **extra}


def out(address, btc):
    return {"scriptpubkey_address": address, "value": int(btc * 1e8)}


def btc_tx(vin, vout):
    return {"txid": "t", "vin": [{"prevout": i} for i in vin], "vout": vout, "status": {"block_time": 1}, "fee": 5}


@pytest.mark.anyio
async def test_every_wallet_is_read_once_and_shared_between_queries(explorer):
    explorer.txs = [evm_tx("small", 5), evm_tx("big", 500)]
    service = WhaleService()
    assert [t["hash"] for t in await service.get_whale_transactions("ethereum", 100, 20)] == ["big"]
    assert [t["hash"] for t in await service.get_whale_transactions("ethereum", 1, 20)] == ["big", "small"]
    assert len(explorer.calls) == len(WHALE_ADDRESSES["ethereum"])


@pytest.mark.anyio
async def test_old_and_failed_transactions_are_left_out(explorer):
    explorer.txs = [evm_tx("ok", 5), evm_tx("old", 900, age=30 * 86400), evm_tx("failed", 900, isError="1")]
    result = await WhaleService().get_whale_transactions("ethereum", 1, 20)
    assert [t["hash"] for t in result] == ["ok"]


@pytest.mark.anyio
async def test_avalanche_uses_its_own_explorer_without_our_key(explorer):
    explorer.txs = [evm_tx("a", 5)]
    await WhaleService().get_whale_transactions("avalanche", 1, 20)
    assert all("routescan" in url and "apikey" not in params for url, params in explorer.calls)
    # Avalanche and Arbitrum are past block 99,999,999, the usual "latest" placeholder.
    assert not any("endblock" in params for _, params in explorer.calls)


@pytest.mark.anyio
async def test_failed_refresh_keeps_the_last_known_data(monkeypatch):
    service = WhaleService()

    async def nothing():
        return []

    monkeypatch.setattr(service, "_fetch_bitcoin_txs", nothing)
    whales_module.stale_cache["whales_bitcoin"] = [{"hash": "x"}]
    assert await service._refresh_txs("bitcoin", {}) == [{"hash": "x"}]


@pytest.mark.anyio
async def test_bitcoin_falls_back_to_the_second_source(monkeypatch):
    class FakeClient:
        async def get(self, url):
            if "mempool" in url:
                raise httpx.ConnectError("down")
            return httpx.Response(200, json=["tx"], request=httpx.Request("GET", url))

    monkeypatch.setattr(whales_module, "http_client", FakeClient())
    assert await WhaleService._bitcoin_get("/x") == ["tx"]


def test_bitcoin_amount_excludes_the_change():
    sent = WhaleService._bitcoin_transfer(btc_tx([out("wallet", 100)], [out("client", 2), out("wallet", 98)]), WALLET)
    assert (sent["value"], sent["from_address"], sent["to_address"]) == (2, "wallet", "client")
    received = WhaleService._bitcoin_transfer(btc_tx([out("client", 9)], [out("wallet", 3), out("client", 6)]), WALLET)
    assert (received["value"], received["from_address"], received["to_address"]) == (3, "client", "wallet")


def test_tracked_wallets_are_well_formed():
    for chain, wallets in WHALE_ADDRESSES.items():
        addresses = [w["address"].lower() if chain != "bitcoin" else w["address"] for w in wallets]
        assert len(addresses) == len(set(addresses))
        if chain not in ("bitcoin", "solana"):
            assert all(re.fullmatch(r"0x[0-9a-f]{40}", a) for a in addresses)
    assert all(c in CHAINS and WHALE_ADDRESSES[c] for c in ALERT_CHAINS)
