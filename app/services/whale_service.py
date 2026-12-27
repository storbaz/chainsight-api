import asyncio
import time
import logging
from statistics import StatisticsError, median
import httpx
from cachetools import TTLCache
from app.services.chains import BITCOIN_QUIET_WALLETS, CHAINS, WHALE_ADDRESSES

logger = logging.getLogger(__name__)

cache = TTLCache(maxsize=200, ttl=600)
stale_cache: dict = {}
http_client = httpx.AsyncClient(timeout=15)

MAX_TX_AGE = 7 * 24 * 3600
RPC_CONCURRENCY = 10
# Transfers of unknown wallets kept per chain, the largest ones.
MAX_UNLABELLED = 3000


class WhaleService:

    def __init__(self):
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self._scanned: dict[str, int] = {}

    async def get_whale_transactions(
        self, chain: str = "ethereum", min_value: float = 100, limit: int = 20
    ) -> list[dict]:
        chain_conf = CHAINS.get(chain)
        if not chain_conf:
            return [{"error": f"Chain '{chain}' not supported. Use: {list(CHAINS.keys())}"}]

        if chain == "solana":
            return await self._get_solana_whales(limit, f"whales_solana_{limit}")

        txs = await self._recent_txs(chain)
        oldest = time.time() - MAX_TX_AGE
        matching = [t for t in txs if t["value"] >= min_value and int(t["timestamp"] or 0) >= oldest]
        if not matching:
            return [{"message": f"No whale transactions found on {chain_conf['name']}"}]
        return sorted(matching, key=lambda t: t["value"], reverse=True)[:limit]

    async def _recent_txs(self, chain: str) -> list[dict]:
        key = f"whales_{chain}"
        if key in cache:
            return cache[key]
        if key in stale_cache:
            task = asyncio.create_task(self._refresh_txs(chain))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return stale_cache[key]
        return await self._refresh_txs(chain)

    async def _refresh_txs(self, chain: str) -> list[dict]:
        key = f"whales_{chain}"
        async with self._locks.setdefault(chain, asyncio.Lock()):
            if key in cache:
                return cache[key]
            fetch = self._fetch_bitcoin_txs() if chain == "bitcoin" else self._fetch_evm_txs(chain)
            # Each source only returns its last minutes, so earlier transfers are kept.
            # Keyed by hash because a transfer between two tracked wallets is reported by both.
            oldest = time.time() - MAX_TX_AGE
            known = [t for t in stale_cache.get(key, []) if int(t["timestamp"] or 0) >= oldest]
            txs = list({t["hash"]: t for t in known + await fetch}.values())
            unlabelled = sorted((t for t in txs if not t["label"]), key=lambda t: t["value"], reverse=True)
            txs = [t for t in txs if t["label"]] + unlabelled[:MAX_UNLABELLED]
            if txs:
                stale_cache[key] = txs
            cache[key] = txs
            return txs

    async def _rpc(self, chain: str, method: str, params: list):
        resp = await http_client.post(
            CHAINS[chain]["rpc"], json={"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
        )
        resp.raise_for_status()
        return resp.json()["result"]

    async def _fetch_evm_txs(self, chain: str) -> list[dict]:
        """Transfers of at least one coin in the blocks added since the last scan."""
        try:
            latest = int(await self._rpc(chain, "eth_blockNumber", []), 16)
        except (httpx.HTTPError, KeyError, ValueError) as e:
            logger.warning("[Whales] %s has no latest block: %s", chain, type(e).__name__)
            return []
        first = max(self._scanned.get(chain, 0), latest - CHAINS[chain]["scan_blocks"]) + 1
        slots = asyncio.Semaphore(RPC_CONCURRENCY)

        async def read(number: int) -> list[dict] | None:
            async with slots:
                try:
                    block = await self._rpc(chain, "eth_getBlockByNumber", [hex(number), True])
                    return self._block_transfers(chain, block) if block else None
                except (httpx.HTTPError, KeyError, ValueError):
                    return None

        blocks = await asyncio.gather(*[read(n) for n in range(first, latest + 1)])
        missing = [first + i for i, transfers in enumerate(blocks) if transfers is None]
        if missing:
            logger.warning("[Whales] %s could not read %d of %d blocks", chain, len(missing), len(blocks))
        # Blocks after the first unread one are read again next time.
        self._scanned[chain] = missing[0] - 1 if missing else latest
        return [t for transfers in blocks if transfers for t in transfers]

    @staticmethod
    def _block_transfers(chain: str, block: dict) -> list[dict]:
        conf = CHAINS[chain]
        labels = {w["address"].lower(): w["label"] for w in WHALE_ADDRESSES.get(chain, [])}
        transfers = []
        for tx in block["transactions"]:
            value = int(tx["value"], 16) / 1e18
            if value < 1:
                continue
            sender, receiver = tx["from"].lower(), (tx["to"] or "").lower()
            transfers.append({
                "chain": chain,
                "label": labels.get(sender) or labels.get(receiver, ""),
                "hash": tx["hash"],
                "from_address": sender,
                "to_address": receiver,
                "value": round(value, 4),
                "token_symbol": conf["symbol"],
                "gas_price": int(tx.get("gasPrice", "0x0"), 16) / 1e9,
                "block_number": int(block["number"], 16),
                "timestamp": str(int(block["timestamp"], 16)),
                "explorer_url": f"{conf['explorer_url']}/tx/{tx['hash']}",
            })
        return transfers

    async def _fetch_bitcoin_txs(self) -> list[dict]:
        # Few requests on purpose: Render's shared IP is quickly rate limited, and
        # mempool.space and Blockstream do not serve it at all.
        wallets = WHALE_ADDRESSES["bitcoin"]
        results = []
        for group in (wallets[:BITCOIN_QUIET_WALLETS], wallets[BITCOIN_QUIET_WALLETS:]):
            try:
                resp = await http_client.get(
                    "https://blockchain.info/multiaddr",
                    params={"active": "|".join(w["address"] for w in group), "n": 100},
                )
                resp.raise_for_status()
                transfers = [self._bitcoin_transfer(tx, group) for tx in resp.json()["txs"] if tx.get("block_height")]
                results.extend(t for t in transfers if t["value"] >= 1)
            except (httpx.HTTPError, ValueError, KeyError) as e:
                logger.warning(f"[Whales] bitcoin error: {e!r}"[:200])
        return results

    @staticmethod
    def _bitcoin_transfer(tx: dict, wallets: list[dict]) -> dict:
        inputs = [i.get("prev_out") or {} for i in tx.get("inputs", [])]
        outputs = tx.get("out", [])

        # Net change of the wallet: the outputs alone would also count the change it gets back.
        def net_change(addr: str) -> int:
            return sum(o["value"] for o in outputs if o.get("addr") == addr) - sum(
                i["value"] for i in inputs if i.get("addr") == addr
            )

        wallet = max(wallets, key=lambda w: abs(net_change(w["address"])))
        addr = wallet["address"]
        net = net_change(addr)
        others = [o for o in (outputs if net < 0 else inputs) if o.get("addr") not in (None, addr)]
        other = max(others, key=lambda o: o["value"], default={}).get("addr", "")
        return {
            "chain": "bitcoin",
            "label": wallet["label"],
            "hash": tx["hash"],
            "from_address": addr if net < 0 else other,
            "to_address": other if net < 0 else addr,
            "value": round(abs(net) / 1e8, 6),
            "token_symbol": "BTC",
            "gas_used": tx.get("fee", 0),
            "gas_price": 0,
            "block_number": tx["block_height"],
            "timestamp": str(tx["time"]),
            "explorer_url": f"https://blockstream.info/tx/{tx['hash']}",
        }

    async def _get_solana_whales(self, limit: int, key: str) -> list[dict]:
        if key in cache:
            return cache[key]
        try:
            SOL_WHALE_ADDRESSES = [
                "5tzFkiKscjHKsN2FzXoyFBfiDjQJt3GFZx8p3bHkxQBY",
                "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM",
            ]

            results = []
            for addr in SOL_WHALE_ADDRESSES:
                try:
                    resp = await http_client.post(
                        "https://api.mainnet-beta.solana.com",
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "getSignaturesForAddress",
                            "params": [addr, {"limit": 10}],
                        },
                        timeout=15,
                    )
                    resp.raise_for_status()
                    sigs = resp.json().get("result", [])

                    for sig in sigs:
                        slot = sig.get("slot", 0)
                        err = sig.get("err")
                        if err:
                            continue
                        results.append({
                            "chain": "solana",
                            "hash": sig.get("signature", ""),
                            "from_address": addr,
                            "to_address": "",
                            "value": 0,
                            "token_symbol": "SOL",
                            "gas_used": sig.get("fee", 0),
                            "gas_price": 0,
                            "block_number": slot,
                            "timestamp": str(sig.get("blockTime", "")),
                            "explorer_url": f"https://solscan.io/tx/{sig.get('signature', '')}",
                        })
                except Exception:
                    continue

            if not results:
                results = [{"message": "No recent Solana whale transactions found"}]
            cache[key] = results[:limit]
            stale_cache[key] = results[:limit]
            return results[:limit]
        except Exception as e:
            return stale_cache.get(key, [{"error": str(e)}])

    async def get_gas_estimate(self, chain: str = "ethereum") -> dict:
        chain_conf = CHAINS.get(chain)
        if not chain_conf:
            return {"error": f"Chain '{chain}' not supported"}

        key = f"gas_{chain}"
        if key in cache:
            return cache[key]

        if chain == "bitcoin":
            try:
                resp = await http_client.get("https://api.blockcypher.com/v1/btc/main", timeout=10)
                resp.raise_for_status()
                fees = resp.json()
                cache[key] = {
                    "chain": "bitcoin",
                    "chain_name": "Bitcoin",
                    "symbol": "BTC",
                    "low": round(fees["low_fee_per_kb"] / 1000, 1),
                    "average": round(fees["medium_fee_per_kb"] / 1000, 1),
                    "fast": round(fees["high_fee_per_kb"] / 1000, 1),
                    "unit": "sat/vB",
                }
                return cache[key]
            except Exception:
                return {"error": "Failed to get Bitcoin fee estimates"}

        try:
            fees = await self._rpc(chain, "eth_feeHistory", ["0x14", "latest", [10, 50, 90]])
            base_fee = int(fees["baseFeePerGas"][-1], 16)
            # Median over the last 20 blocks of the tips paid by the 10th, 50th and 90th percentile.
            low, average, fast = (
                round((base_fee + median(int(tips[i], 16) for tips in fees["reward"])) / 1e9, 6) for i in range(3)
            )
        except (httpx.HTTPError, KeyError, ValueError, TypeError, StatisticsError):
            return {"error": f"Failed to get gas for {chain}"}
        cache[key] = {
            "chain": chain,
            "chain_name": chain_conf["name"],
            "symbol": chain_conf["symbol"],
            "low": low,
            "average": average,
            "fast": fast,
            "base_fee": round(base_fee / 1e9, 6),
            "unit": "gwei",
        }
        return cache[key]

    async def get_all_chains_gas(self) -> list[dict]:
        results = await asyncio.gather(
            *[self.get_gas_estimate(chain) for chain in CHAINS]
        )
        return results


whale_service = WhaleService()
