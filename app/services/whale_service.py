import asyncio
import time
import logging
import httpx
from cachetools import TTLCache
from app.config import settings
from app.services.chains import BITCOIN_QUIET_WALLETS, CHAINS, WHALE_ADDRESSES

logger = logging.getLogger(__name__)

cache = TTLCache(maxsize=200, ttl=600)
stale_cache: dict = {}
http_client = httpx.AsyncClient(timeout=15)

MAX_TX_AGE = 7 * 24 * 3600
# Free plans allow 3 requests/s on Etherscan and 2 on Routescan.
EXPLORER_INTERVAL = 0.55


class WhaleService:

    def __init__(self):
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self._explorer_lock = asyncio.Lock()

    async def get_whale_transactions(
        self, chain: str = "ethereum", min_value: float = 100, limit: int = 20
    ) -> list[dict]:
        chain_conf = CHAINS.get(chain)
        if not chain_conf:
            return [{"error": f"Chain '{chain}' not supported. Use: {list(CHAINS.keys())}"}]

        if chain == "solana":
            return await self._get_solana_whales(limit, f"whales_solana_{limit}")

        txs = await self._recent_txs(chain, chain_conf)
        oldest = time.time() - MAX_TX_AGE
        matching = [t for t in txs if t["value"] >= min_value and int(t["timestamp"] or 0) >= oldest]
        if not matching:
            return [{"message": f"No whale transactions found on {chain_conf['name']}"}]
        return sorted(matching, key=lambda t: t["value"], reverse=True)[:limit]

    async def _recent_txs(self, chain: str, chain_conf: dict) -> list[dict]:
        key = f"whales_{chain}"
        if key in cache:
            return cache[key]
        if key in stale_cache:
            task = asyncio.create_task(self._refresh_txs(chain, chain_conf))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return stale_cache[key]
        return await self._refresh_txs(chain, chain_conf)

    async def _refresh_txs(self, chain: str, chain_conf: dict) -> list[dict]:
        key = f"whales_{chain}"
        async with self._locks.setdefault(chain, asyncio.Lock()):
            if key in cache:
                return cache[key]
            fetch = self._fetch_bitcoin_txs() if chain == "bitcoin" else self._fetch_evm_whales(chain, chain_conf)
            # Busy wallets only return their last minutes, so earlier transfers are kept.
            # Keyed by hash because a transfer between two tracked wallets is reported by both.
            oldest = time.time() - MAX_TX_AGE
            known = [t for t in stale_cache.get(key, []) if int(t["timestamp"] or 0) >= oldest]
            txs = list({t["hash"]: t for t in known + await fetch}.values())
            if txs:
                stale_cache[key] = txs
            cache[key] = txs
            return txs

    async def _fetch_evm_whales(self, chain: str, chain_conf: dict, min_value: float = 1) -> list[dict]:
        addresses = WHALE_ADDRESSES.get(chain, [])
        has_blockscout = bool(chain_conf.get("blockscout_api"))
        logger.info(f"[Whales] chain={chain} blockscout={has_blockscout}")

        all_results = await self._fetch_evm_txs(
            chain, chain_conf, addresses, min_value,
            api_url=chain_conf.get("txlist_api", settings.ETHERSCAN_BASE_URL),
            extra_params={} if "txlist_api" in chain_conf else {
                "chainid": chain_conf.get("chain_id", 1), "apikey": settings.ETHERSCAN_API_KEY,
            },
        )

        if not all_results and has_blockscout:
            logger.info(f"[Whales] {chain} Etherscan empty, trying BlockScout txlist")
            all_results = await self._fetch_evm_txs(
                chain, chain_conf, addresses, min_value,
                api_url=chain_conf["blockscout_api"],
                extra_params={},
            )

        if not all_results and has_blockscout:
            logger.info(f"[Whales] {chain} BlockScout txlist empty, trying tokentx")
            all_results = await self._fetch_evm_txs(
                chain, chain_conf, addresses, min_value,
                api_url=chain_conf["blockscout_api"],
                extra_params={},
                action="tokentx",
            )

        if not all_results:
            logger.info(f"[Whales] {chain} explorer empty, trying RPC")
            all_results = await self._get_rpc_whales(chain, chain_conf, min_value)

        return all_results

    async def _fetch_evm_txs(
        self, chain: str, chain_conf: dict, addresses: list[dict],
        min_value: float, api_url: str, extra_params: dict, action: str = "txlist",
    ) -> list[dict]:
        symbol = chain_conf["symbol"]
        all_results = []

        async def _fetch_addr_txs(addr_info: dict) -> list[dict]:
            try:
                params = {
                    "module": "account",
                    "action": action,
                    "address": addr_info["address"],
                    "page": 1,
                    "offset": 200,
                    "sort": "desc",
                }
                params.update(extra_params)
                async with self._explorer_lock:
                    await asyncio.sleep(EXPLORER_INTERVAL)
                resp = await http_client.get(api_url, params=params)
                resp.raise_for_status()
                data = resp.json()
                result = data.get("result", [])
                if isinstance(result, str):
                    logger.info(f"[Whales] {chain} addr={addr_info['address'][:12]}... {action} msg={result[:100]}")
                    return []
                logger.info(f"[Whales] {chain} addr={addr_info['address'][:12]}... {action} got {len(result)} txs")
                results = []
                for tx in result:
                    if tx.get("isError") == "1":
                        continue
                    if action == "tokentx":
                        decimals = int(tx.get("tokenDecimal", 18))
                        value_token = abs(int(tx.get("value", "0"))) / (10 ** decimals) if decimals else 0
                        token_name = tx.get("tokenSymbol", symbol)
                        value = value_token
                    else:
                        value = int(tx.get("value", "0")) / 1e18
                        token_name = symbol
                    if value >= min_value:
                        results.append({
                            "chain": chain,
                            "label": addr_info.get("label", ""),
                            "hash": tx.get("hash"),
                            "from_address": tx.get("from"),
                            "to_address": tx.get("to"),
                            "value": round(value, 4),
                            "token_symbol": token_name,
                            "gas_used": int(tx.get("gasUsed", 0)),
                            "gas_price": int(tx.get("gasPrice", 0)) / 1e9,
                            "block_number": int(tx.get("blockNumber", 0)),
                            "timestamp": tx.get("timeStamp", ""),
                            "explorer_url": f"{chain_conf['explorer_url']}/tx/{tx.get('hash', '')}",
                        })
                return results
            except Exception as e:
                logger.warning(f"[Whales] {chain} addr={addr_info['address'][:12]}... error: {e}")
                return []

        if addresses:
            addr_results = await asyncio.gather(
                *[_fetch_addr_txs(a) for a in addresses]
            )
            for r in addr_results:
                all_results.extend(r)

        return all_results

    async def _get_rpc_whales(
        self, chain: str, chain_conf: dict, min_value: float
    ) -> list[dict]:
        rpc = chain_conf.get("rpc", "")
        if not rpc:
            return []
        whale_addrs = {a["address"].lower() for a in WHALE_ADDRESSES.get(chain, [])}
        if not whale_addrs:
            return []
        symbol = chain_conf["symbol"]
        try:
            resp = await http_client.post(
                rpc,
                json={"jsonrpc": "2.0", "method": "eth_blockNumber", "params": [], "id": 1},
                timeout=10,
            )
            resp.raise_for_status()
            latest_hex = resp.json().get("result", "0x0")
            latest = int(latest_hex, 16)
        except Exception:
            return []
        results = []
        blocks_to_scan = 15
        for i in range(blocks_to_scan):
            block_num = latest - i
            block_hex = hex(block_num)
            try:
                resp = await http_client.post(
                    rpc,
                    json={
                        "jsonrpc": "2.0",
                        "method": "eth_getBlockByNumber",
                        "params": [block_hex, True],
                        "id": 1,
                    },
                    timeout=15,
                )
                resp.raise_for_status()
                block = resp.json().get("result", {})
                if not block:
                    continue
                ts = int(block.get("timestamp", "0x0"), 16)
                for tx in block.get("transactions", []):
                    if not isinstance(tx, dict):
                        continue
                    tx_from = (tx.get("from") or "").lower()
                    tx_to = (tx.get("to") or "").lower()
                    if tx_from not in whale_addrs and tx_to not in whale_addrs:
                        continue
                    value_hex = tx.get("value", "0x0")
                    value_native = int(value_hex, 16) / 1e18
                    if value_native < min_value:
                        continue
                    label = ""
                    for a in WHALE_ADDRESSES.get(chain, []):
                        if a["address"].lower() in (tx_from, tx_to):
                            label = a.get("label", "")
                            break
                    results.append({
                        "chain": chain,
                        "label": label,
                        "hash": tx.get("hash", ""),
                        "from_address": tx.get("from", ""),
                        "to_address": tx.get("to", ""),
                        "value": round(value_native, 4),
                        "token_symbol": symbol,
                        "gas_used": int(tx.get("gas", "0x0"), 16) if isinstance(tx.get("gas"), str) else 0,
                        "gas_price": int(tx.get("gasPrice", "0x0"), 16) / 1e9 if isinstance(tx.get("gasPrice"), str) else 0,
                        "block_number": block_num,
                        "timestamp": str(ts),
                        "explorer_url": f"{chain_conf['explorer_url']}/tx/{tx.get('hash', '')}",
                    })
            except Exception:
                continue
        return results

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

        rpc = chain_conf["rpc"]

        base_gwei = 0

        # Try RPC first
        try:
            rpc_resp = await http_client.post(
                rpc,
                json={"jsonrpc": "2.0", "method": "eth_gasPrice", "params": [], "id": 1},
                timeout=10,
            )
            rpc_resp.raise_for_status()
            hex_price = rpc_resp.json().get("result", "0x0")
            base_gwei = int(hex_price, 16) / 1e9
        except Exception:
            pass

        # Try Etherscan gas oracle (best source)
        if chain_conf.get("gas_api") == "etherscan" and settings.ETHERSCAN_API_KEY:
            try:
                resp = await http_client.get(
                    settings.ETHERSCAN_BASE_URL,
                    params={
                        "chainid": chain_conf["chain_id"],
                        "module": "gastracker",
                        "action": "gasoracle",
                        "apikey": settings.ETHERSCAN_API_KEY,
                    },
                    timeout=10,
                )
                resp.raise_for_status()
                result = resp.json().get("result", {})
                if isinstance(result, dict) and "SafeGasPrice" in result:
                    gas = {
                        "chain": chain,
                        "chain_name": chain_conf["name"],
                        "symbol": chain_conf["symbol"],
                        "low": float(result.get("SafeGasPrice", 0)),
                        "average": float(result.get("ProposeGasPrice", 0)),
                        "fast": float(result.get("FastGasPrice", 0)),
                        "base_fee": float(result.get("suggestBaseFee", 0)),
                        "unit": "gwei",
                    }
                    cache[key] = gas
                    return gas
            except Exception:
                pass

        # Try Blocknative public API (no key needed, ETH only)
        if chain == "ethereum" and base_gwei == 0:
            try:
                resp = await http_client.get(
                    "https://api.blocknative.com/gasprices/blockprices",
                    headers={"Authorization": settings.ETHERSCAN_API_KEY or "public"},
                    timeout=10,
                )
                if resp.status_code == 200:
                    bp = resp.json().get("blockPrices", [{}])[0].get("estimatedPrices", [{}])
                    if bp:
                        base_gwei = bp[0].get("price", 20)
            except Exception:
                pass

        if base_gwei > 0:
            gas = {
                "chain": chain,
                "chain_name": chain_conf["name"],
                "symbol": chain_conf["symbol"],
                "low": round(base_gwei * 0.9, 4),
                "average": round(base_gwei, 4),
                "fast": round(base_gwei * 1.2, 4),
                "base_fee": round(base_gwei, 4),
                "unit": "gwei",
            }
            cache[key] = gas
            return gas

        return cache.get(key, {"error": f"Failed to get gas for {chain}. Set ETHERSCAN_API_KEY on Render."})

    async def get_all_chains_gas(self) -> list[dict]:
        results = await asyncio.gather(
            *[self.get_gas_estimate(chain) for chain in CHAINS]
        )
        return results


whale_service = WhaleService()
