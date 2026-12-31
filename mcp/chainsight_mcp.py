"""ChainSight MCP Server — Crypto intelligence tools for AI agents."""

from __future__ import annotations
import os
from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx
from fastmcp import FastMCP
from pydantic import Field

mcp = FastMCP(
    name="chainsight",
    instructions="Crypto intelligence tools. Use get_top_coins for market data, "
                 "get_coin_detail for specific tokens, get_fear_greed_index for sentiment, "
                 "get_whale_transactions for on-chain activity. "
                 "Market data is provided by CoinLore (https://www.coinlore.com): "
                 "keep that credit when showing it.",
    version="1.0.0",
)

# The API runs on a free server that can take a while to wake up.
TIMEOUT = 60
READ_ONLY = {"readOnlyHint": True, "openWorldHint": True}

CHAINSIGHT_BASE = os.environ.get("CHAINSIGHT_BASE_URL", "https://chainsight-api.onrender.com")
# All its users share one address: with the secret, the API does not apply the limit for direct calls.
API_HEADERS = {"X-RapidAPI-Proxy-Secret": os.environ.get("RAPIDAPI_PROXY_SECRET", "")}
http_client = httpx.AsyncClient(base_url=CHAINSIGHT_BASE, timeout=TIMEOUT, headers=API_HEADERS)


WhaleChain = Literal["ethereum", "polygon", "arbitrum", "avalanche"]
GasChain = Literal["ethereum", "bitcoin", "bsc", "polygon", "arbitrum", "base", "optimism", "avalanche"]


async def _get(path: str, **params: Any) -> Any:
    resp = await http_client.get(path, params={k: v for k, v in params.items() if v is not None})
    resp.raise_for_status()
    return resp.json()


@mcp.tool(tags={"crypto", "market", "price"}, annotations=READ_ONLY)
async def get_top_coins(
    limit: Annotated[int, Field(description="Number of coins (1-250)", ge=1, le=250)] = 20,
    currency: Annotated[str, Field(description="Price currency (usd, eur, btc)")] = "usd",
) -> list[dict]:
    """Get top cryptocurrencies ranked by market cap with real-time prices."""
    return await _get("/v1/market/top", limit=limit, currency=currency)


@mcp.tool(tags={"crypto", "coin", "detail"}, annotations=READ_ONLY)
async def get_coin_detail(
    coin_id: Annotated[str, Field(description="Coin ID (e.g., bitcoin, ethereum, solana)")],
    currency: Annotated[str, Field(description="Price currency")] = "usd",
) -> dict:
    """Get detailed data for a specific cryptocurrency including price, supply, ATH, and changes."""
    return await _get(f"/v1/market/coin/{quote(coin_id, safe='')}", currency=currency)


@mcp.tool(tags={"crypto", "search"}, annotations=READ_ONLY)
async def search_coins(
    query: Annotated[str, Field(description="Search term (name or symbol)")],
) -> list[dict]:
    """Search for cryptocurrencies by name or symbol."""
    return await _get("/v1/market/search", query=query)


@mcp.tool(tags={"crypto", "market", "global"}, annotations=READ_ONLY)
async def get_global_market() -> dict:
    """Get global crypto market data: total market cap, volume, dominance percentages."""
    return await _get("/v1/market/global")


@mcp.tool(tags={"crypto", "sentiment", "fear", "greed"}, annotations=READ_ONLY)
async def get_fear_greed_index() -> dict:
    """Get the current Crypto Fear & Greed Index (0-100). Used for market sentiment analysis."""
    return await _get("/v1/market/fear-greed")


@mcp.tool(tags={"crypto", "sentiment", "history"}, annotations=READ_ONLY)
async def get_fear_greed_history(
    limit: Annotated[int, Field(description="Number of days (1-365)", ge=1, le=365)] = 30,
) -> list[dict]:
    """Get historical Fear & Greed Index values for trend analysis."""
    return await _get("/v1/market/fear-greed/history", limit=limit)


@mcp.tool(tags={"crypto", "whales"}, annotations=READ_ONLY)
async def get_whale_transactions(
    chain: WhaleChain = "ethereum",
    min_value: Annotated[float, Field(description="Minimum amount in the chain's native coin (e.g. ETH)", ge=1)] = 100,
    limit: Annotated[int, Field(description="Number of transactions (1-100)", ge=1, le=100)] = 20,
) -> list[dict]:
    """Get the largest recent transfers on a chain. `label` names the exchange when one of its wallets takes part."""
    return await _get(f"/v1/whales/chain/{chain}", min_value=min_value, limit=limit)


@mcp.tool(tags={"crypto", "gas"}, annotations=READ_ONLY)
async def get_gas_estimate(
    chain: GasChain = "ethereum",
) -> dict:
    """Get current gas prices (low, average, fast) for a chain."""
    return await _get("/v1/whales/gas", chain=chain)


if __name__ == "__main__":
    mcp.run()
