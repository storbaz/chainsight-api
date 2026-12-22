import asyncio
from collections import Counter

import httpx
from cachetools import TTLCache
from app.config import settings

# Shared: creating a client loads the TLS certificates, which stalls the whole
# server for seconds on a small CPU.
http_client = httpx.AsyncClient(timeout=40)
cache = TTLCache(maxsize=100, ttl=600)
yields_cache = TTLCache(maxsize=1, ttl=3600)

# The endpoints never return more than this.
MAX_PROTOCOLS = 100
MAX_POOLS_PER_CHAIN = 100


class DeFiService:

    def __init__(self):
        self._pools_lock = asyncio.Lock()

    async def get_top_protocols(self, limit: int = 20) -> list[dict]:
        if "protocols" in cache:
            return cache["protocols"][:limit]
        resp = await http_client.get(f"{settings.DEFILLAMA_BASE_URL}/protocols")
        resp.raise_for_status()
        protocols = resp.json()
        protocols.sort(key=lambda x: x.get("tvl") or 0, reverse=True)
        result = [
            {
                "name": p.get("name"),
                "slug": p.get("slug"),
                "category": p.get("category"),
                "chain": p.get("chain") or ", ".join(p.get("chains", [])),
                "tvl": p.get("tvl", 0),
                "change_1d": p.get("change_1d"),
                "change_7d": p.get("change_7d"),
                "mcap": p.get("mcap"),
                "fdv": p.get("fdv"),
                "url": p.get("url"),
            }
            for p in protocols[:MAX_PROTOCOLS]
        ]
        cache["protocols"] = result
        return result[:limit]

    async def get_protocol_tvl(self, protocol_slug: str) -> dict:
        key = f"tvl_{protocol_slug}"
        if key in cache:
            return cache[key]
        resp = await http_client.get(f"{settings.DEFILLAMA_BASE_URL}/tvl/{protocol_slug}")
        resp.raise_for_status()
        result = {"protocol": protocol_slug, "tvl": resp.json()}
        cache[key] = result
        return result

    async def get_yields(self, chain: str | None = None, limit: int = 20) -> list[dict]:
        pools = await self._get_pools()
        if chain:
            pools = [p for p in pools if (p["chain"] or "").lower() == chain.lower()]
        return pools[:limit]

    async def _get_pools(self) -> list[dict]:
        """Largest pools of every chain. The source is a 12 MB file, so only what can be served is kept."""
        async with self._pools_lock:
            if "pools" in yields_cache:
                return yields_cache["pools"]
            resp = await http_client.get(f"{settings.DEFILLAMA_YIELDS_URL}/pools")
            resp.raise_for_status()
            pools = sorted(resp.json()["data"], key=lambda p: p.get("tvlUsd") or 0, reverse=True)
            kept, per_chain = [], Counter()
            for p in pools:
                per_chain[p.get("chain")] += 1
                if per_chain[p.get("chain")] > MAX_POOLS_PER_CHAIN:
                    continue
                kept.append({
                    "pool": p.get("pool"),
                    "project": p.get("project"),
                    "chain": p.get("chain"),
                    "symbol": p.get("symbol"),
                    "tvlUsd": p.get("tvlUsd") or 0,
                    "apy": p.get("apy") or 0,
                    "apyBase": p.get("apyBase"),
                    "apyReward": p.get("apyReward"),
                    "rewardTokens": p.get("rewardTokens"),
                    "il7d": p.get("il7d"),
                    "apyPct7d": p.get("apyPct7D"),
                })
            yields_cache["pools"] = kept
            return kept

    async def get_stablecoins(self) -> list[dict]:
        if "stablecoins" in cache:
            return cache["stablecoins"]
        resp = await http_client.get(f"{settings.DEFILLAMA_STABLECOINS_URL}/stablecoins")
        resp.raise_for_status()
        coins = resp.json().get("peggedAssets", [])
        coins.sort(key=lambda x: x.get("circulating", {}).get("peggedUSD", 0), reverse=True)
        result = [
            {
                "name": c.get("name"),
                "symbol": c.get("symbol"),
                "circulating_usd": c.get("circulating", {}).get("peggedUSD", 0),
                "chain_circulating": {
                    chain: data.get("current", {}).get("peggedUSD", 0)
                    for chain, data in c.get("chainCirculating", {}).items()
                },
            }
            for c in coins[:20]
        ]
        cache["stablecoins"] = result
        return result


defi_service = DeFiService()
