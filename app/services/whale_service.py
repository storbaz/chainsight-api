import asyncio
import time
import logging
import httpx
from cachetools import TTLCache
from app.config import settings
from app.services.chains import CHAINS, WHALE_ADDRESSES

logger = logging.getLogger(__name__)

cache = TTLCache(maxsize=200, ttl=600)
stale_cache: dict = {}
http_client = httpx.AsyncClient(timeout=15)


class WhaleService:

    async def get_whale_transactions(
        self, chain: str = "ethereum", min_value: float = 100, limit: int = 20
    ) -> list[dict]:
        chain_conf = CHAINS.get(chain)
        if not chain_conf:
            return [{"error": f"Chain '{chain}' not supported. Use: {list(CHAINS.keys())}"}]

        key = f"whales_{chain}_{min_value}_{limit}"
        if key in cache:
            return cache[key]

        if key in stale_cache:
            asyncio.create_task(self._refresh_whales(chain, chain_conf, min_value, limit, key))
            return stale_cache[key]

        if chain == "bitcoin":
            return await self._get_bitcoin_whales(min_value, limit, key)
        if chain == "solana":
            return await self._get_solana_whales(min_value, limit, key)

        return await self._get_evm_whales(chain, chain_conf, min_value, limit, key)

    async def _refresh_whales(self, chain, chain_conf, min_value, limit, key):
        try:
            if chain == "bitcoin":
                result = await self._get_bitcoin_whales(min_value, limit, key)
            elif chain == "solana":
                result = await self._get_solana_whales(min_value, limit, key)
            else:
                result = await self._get_evm_whales(chain, chain_conf, min_value, limit, key)
            stale_cache[key] = result
        except Exception:
            pass

    async def _get_evm_whales(
        self, chain: str, chain_conf: dict, min_value: float, limit: int, key: str
    ) -> list[dict]:
        addresses = WHALE_ADDRESSES.get(chain, [])
        if not addresses:
            cache[key] = [{"message": f"No whale addresses configured for {chain_conf['name']}"}]
            return cache[key]

        has_blockscout = bool(chain_conf.get("blockscout_api"))
        logger.info(f"[Whales] chain={chain} blockscout={has_blockscout}")

        all_results = await self._fetch_evm_txs(
            chain, chain_conf, addresses, min_value,
            api_url=settings.ETHERSCAN_BASE_URL,
            extra_params={"chainid": chain_conf.get("chain_id", 1), "apikey": settings.ETHERSCAN_API_KEY},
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
            all_results = await self._get_rpc_whales(chain, chain_conf, min_value, key)

        all_results.sort(key=lambda x: x.get("value", 0), reverse=True)
        if not all_results:
            all_results = [{"message": f"No whale transactions found on {chain_conf['name']}"}]
        cache[key] = all_results[:limit]
        stale_cache[key] = all_results[:limit]
        return all_results[:limit]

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
                    "startblock": 0,
                    "endblock": 99999999,
                    "page": 1,
                    "offset": 30,
                    "sort": "desc",
                }
                params.update(extra_params)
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
                *[_fetch_addr_txs(a) for a in addresses[:3]]
            )
            for r in addr_results:
                all_results.extend(r)

        return all_results

    async def _get_rpc_whales(
        self, chain: str, chain_conf: dict, min_value: float, key: str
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

    async def _get_bitcoin_whales(self, min_value: float, limit: int, key: str) -> list[dict]:
        try:
            BTC_WHALE_ADDRESSES = [
                "34xp4vRoCGJym3xR7yCVPFHoCNxv4Twseo",
                "bc1qgdjqv0av3q56jvd82tkdjpy7gd6pfv9e2m7embe69vu7d2z589qqkthy6",
                "1LQoKistAqcGDMjN3JbujYRe3eXvsYcTe6",
                "3Kzh9qAqVWQhEsfQz7zEQL1EuSx5tyNLNS",
            ]

            all_results = []
            for addr in BTC_WHALE_ADDRESSES[:2]:
                try:
                    resp = await http_client.get(
                        f"https://blockstream.info/api/address/{addr}/txs",
                        timeout=15,
                    )
                    resp.raise_for_status()
                    txs = resp.json()

                    for tx in txs[:10]:
                        total_out = sum(o.get("value", 0) for o in tx.get("vout", []))
                        btc_value = total_out / 1e8
                        if btc_value >= min_value:
                            status = tx.get("status", {})
                            all_results.append({
                                "chain": "bitcoin",
                                "hash": tx.get("txid", ""),
                                "from_address": addr[:12] + "...",
                                "to_address": tx.get("vout", [{}])[0].get("scriptpubkey_address", "")[:12] + "..." if tx.get("vout") else "",
                                "value": round(btc_value, 6),
                                "token_symbol": "BTC",
                                "gas_used": tx.get("fee", 0),
                                "gas_price": 0,
                                "block_number": status.get("block_height", 0),
                                "timestamp": str(status.get("block_time", "")),
                                "explorer_url": f"https://blockstream.info/tx/{tx.get('txid', '')}",
                            })
                except Exception:
                    continue

            if not all_results:
                all_results = [{"message": "No whale BTC transactions found"}]
            all_results.sort(key=lambda x: x.get("value", 0), reverse=True)
            cache[key] = all_results[:limit]
            stale_cache[key] = all_results[:limit]
            return all_results[:limit]
        except Exception as e:
            return stale_cache.get(key, [{"error": str(e)}])

    async def _get_solana_whales(self, min_value: float, limit: int, key: str) -> list[dict]:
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

        if chain == "bitcoin":
            try:
                resp = await http_client.get("https://blockstream.info/api/fee-estimates", timeout=10)
                resp.raise_for_status()
                fees = resp.json()
                return {
                    "chain": "bitcoin",
                    "chain_name": "Bitcoin",
                    "symbol": "BTC",
                    "low": fees.get("144", 1),
                    "average": fees.get("6", 5),
                    "fast": fees.get("1", 20),
                    "unit": "sat/vB",
                }
            except Exception:
                return {"error": "Failed to get Bitcoin fee estimates"}

        key = f"gas_{chain}"
        if key in cache:
            return cache[key]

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
