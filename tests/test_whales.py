import re
import time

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


BINANCE = WHALE_ADDRESSES["ethereum"][2]["address"]


@pytest.fixture
def node(monkeypatch):
    """A chain whose blocks hold the transactions given for them."""
    class FakeNode:
        def __init__(self):
            self.latest, self.txs, self.read, self.broken = 1000, {}, [], set()

        async def rpc(self, chain, method, params):
            if method == "eth_blockNumber":
                return hex(self.latest)
            number = int(params[0], 16)
            self.read.append(number)
            if number in self.broken:
                raise KeyError("result")
            return {"number": hex(number), "timestamp": hex(int(time.time())), "transactions": self.txs.get(number, [])}

    fake = FakeNode()
    monkeypatch.setattr(WhaleService, "_rpc", lambda self, *args: fake.rpc(*args))
    return fake


def evm_tx(hash_, ether, sender="0xaa", to="0xbb"):
    return {"hash": hash_, "value": hex(int(ether * 1e18)), "from": sender, "to": to, "gasPrice": "0x1"}


def out(address, btc):
    return {"addr": address, "value": int(btc * 1e8)}


def btc_tx(vin, vout):
    return {"hash": "t", "inputs": [{"prev_out": i} for i in vin], "out": vout, "time": 1, "block_height": 1}


@pytest.mark.anyio
async def test_blocks_are_read_once_and_shared_between_queries(node):
    node.txs[1000] = [evm_tx("small", 5, to=None), evm_tx("big", 500, sender=BINANCE.upper().replace("X", "x")), evm_tx("dust", 0.5)]
    service = WhaleService()
    assert [(t["hash"], t["label"]) for t in await service.get_whale_transactions("ethereum", 100, 20)] == [("big", "Binance")]
    assert [t["hash"] for t in await service.get_whale_transactions("ethereum", 1, 20)] == ["big", "small"]
    assert len(node.read) == len(set(node.read)) == CHAINS["ethereum"]["scan_blocks"]


@pytest.mark.anyio
async def test_next_scan_only_reads_new_and_unread_blocks(node):
    service = WhaleService()
    node.broken = {999}
    await service._fetch_evm_txs("ethereum")
    node.read.clear()
    node.broken, node.latest = set(), 1002
    await service._fetch_evm_txs("ethereum")
    assert sorted(node.read) == [999, 1000, 1001, 1002]


@pytest.mark.anyio
async def test_exchange_transfers_are_kept_over_unknown_ones(node, monkeypatch):
    monkeypatch.setattr(whales_module, "MAX_UNLABELLED", 1)
    node.txs[1000] = [evm_tx("a", 50), evm_tx("b", 60), evm_tx("exchange", 2, to=BINANCE)]
    assert {t["hash"] for t in await WhaleService()._refresh_txs("ethereum")} == {"b", "exchange"}


@pytest.mark.anyio
async def test_gas_comes_from_the_tips_of_the_last_blocks(monkeypatch):
    async def rpc(self, chain, method, params):
        return {"baseFeePerGas": ["0x1", hex(10 ** 9)], "reward": [[hex(10 ** 9 * n) for n in (1, 2, 5)]] * 3}

    monkeypatch.setattr(WhaleService, "_rpc", rpc)
    gas = await WhaleService().get_gas_estimate("polygon")
    assert (gas["low"], gas["average"], gas["fast"], gas["base_fee"]) == (2, 3, 6, 1)


@pytest.mark.anyio
async def test_failed_refresh_keeps_the_last_known_data(monkeypatch):
    service = WhaleService()

    async def nothing():
        return []

    monkeypatch.setattr(service, "_fetch_bitcoin_txs", nothing)
    recent = {"hash": "x", "label": "Binance", "timestamp": str(int(time.time()))}
    whales_module.stale_cache["whales_bitcoin"] = [recent, {"hash": "old", "timestamp": "1"}]
    assert await service._refresh_txs("bitcoin") == [recent]


def test_bitcoin_amount_excludes_the_change():
    sent = WhaleService._bitcoin_transfer(btc_tx([out("wallet", 100)], [out("client", 2), out("wallet", 98)]), [WALLET, {"address": "idle", "label": "OKX"}])
    assert (sent["value"], sent["from_address"], sent["to_address"]) == (2, "wallet", "client")
    received = WhaleService._bitcoin_transfer(btc_tx([out("client", 9)], [out("wallet", 3), out("client", 6)]), [WALLET, {"address": "idle", "label": "OKX"}])
    assert (received["value"], received["from_address"], received["to_address"]) == (3, "client", "wallet")


def test_tracked_wallets_are_well_formed():
    for chain, wallets in WHALE_ADDRESSES.items():
        addresses = [w["address"].lower() if chain != "bitcoin" else w["address"] for w in wallets]
        assert len(addresses) == len(set(addresses))
        if chain not in ("bitcoin", "solana"):
            assert all(re.fullmatch(r"0x[0-9a-f]{40}", a) for a in addresses)
    assert all(c in CHAINS and WHALE_ADDRESSES[c] for c in ALERT_CHAINS)
