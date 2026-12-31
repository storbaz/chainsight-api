from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from app.services.market_service import market_service
from app.services.sentiment_service import sentiment_service
from app.services.chains import CHAIN_TOKEN_MAP

router = APIRouter(prefix="/market", tags=["Market"])


@router.get("/top")
async def get_top_coins(
    limit: int = Query(20, ge=1, le=250, description="Number of coins to return"),
    currency: str = Query("usd", max_length=10, description="Fiat currency (usd, eur, gbp, jpy)"),
):
    """Get top cryptocurrencies ranked by market cap.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    return await market_service.get_top_coins(limit=limit, currency=currency)


@router.get("/coin/{coin_id}")
async def get_coin_detail(
    coin_id: Annotated[str, Path(max_length=100)],
    currency: str = Query("usd", max_length=10, description="Fiat currency"),
):
    """Get detailed data for a single coin (price, market cap, volume, supply, all-time high).

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    result = await market_service.get_coin_detail(coin_id=coin_id, currency=currency)
    if result.get("error") == "unavailable":
        raise HTTPException(status_code=503, detail="Market data is temporarily unavailable")
    if "error" in result:
        raise HTTPException(status_code=404, detail="Coin not found")
    return result


@router.get("/coins")
async def get_coins_bulk(
    ids: str = Query(..., max_length=3000, description="Comma-separated coin IDs (e.g. 'bitcoin,ethereum,solana')"),
    currency: str = Query("usd", max_length=10, description="Fiat currency"),
):
    """Get current prices and basic data for multiple coins at once.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    id_list = [i.strip() for i in ids.split(",") if i.strip()]
    if not id_list:
        raise HTTPException(status_code=400, detail="At least one coin ID required")
    if len(id_list) > 100:
        raise HTTPException(status_code=400, detail="Max 100 coin IDs")
    return await market_service.get_coins_bulk(ids=id_list, currency=currency)


@router.get("/compare")
async def compare_coins(
    coin1: str = Query(..., max_length=100, description="First coin ID (e.g. 'bitcoin')"),
    coin2: str = Query(..., max_length=100, description="Second coin ID (e.g. 'ethereum')"),
    currency: str = Query("usd", max_length=10, description="Fiat currency"),
):
    """Compare two coins side by side: price, market cap, volume, price changes.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    result = await market_service.compare_coins(coin1=coin1, coin2=coin2, currency=currency)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.get("/trending")
async def get_trending(currency: str = Query("usd", max_length=10, description="Fiat currency")):
    """Get trending coins: the 20 that rose most in the last 24 hours.

    Very small or thinly traded coins are left out.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    return await market_service.get_trending(currency=currency)


@router.get("/global")
async def get_global_data():
    """Get global crypto market stats: total market cap, volume, BTC dominance, active coins.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    return await market_service.get_global_data()


@router.get("/search")
async def search_coins(query: str = Query(..., min_length=1, max_length=100, description="Search query (e.g. 'solana')")):
    """Search for coins by name or symbol.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    return await market_service.search_coins(query=query)


@router.get("/history")
async def get_price_history(
    coin_id: str = Query(..., max_length=100, description="Coin ID (e.g. 'bitcoin')"),
    days: int = Query(30, ge=1, le=365, description="Number of days of price history"),
    currency: str = Query("usd", max_length=10, description="Fiat currency (usd, eur, gbp, jpy and about 25 more with a daily European Central Bank rate)"),
):
    """Get historical daily prices for a coin (used for charts and analysis).

    Currencies other than the US dollar are converted with the daily reference rates of the
    European Central Bank, which are free on its website.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    result = await market_service.get_price_history(coin_id=coin_id, days=days, currency=currency)
    if "error" in result:
        raise HTTPException(status_code=502, detail=result["error"])
    return result


@router.get("/correlation")
async def get_correlation(
    ids: str = Query(..., max_length=3000, description="Comma-separated asset IDs (e.g. 'bitcoin,ethereum,solana')"),
    days: int = Query(30, ge=7, le=365, description="Days of history for correlation calculation"),
):
    """Calculate price correlation matrix between up to 5 coins, in US dollars.

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    id_list = [i.strip() for i in ids.split(",") if i.strip()]
    if len(id_list) < 2:
        raise HTTPException(status_code=400, detail="At least 2 assets required for correlation")
    if len(id_list) > 5:
        raise HTTPException(status_code=400, detail="Max 5 assets")
    if any(i.lower() in ("s&p500", "s&p 500", "sp500", "spy", "^gspc") for i in id_list):
        raise HTTPException(status_code=400, detail="The S&P 500 is no longer available, use coin IDs only")
    result = await market_service.get_correlation(coin_ids=id_list, days=days)
    if "error" in result:
        raise HTTPException(status_code=502, detail=result["error"])
    return result


@router.get("/fear-greed")
async def get_fear_greed_index():
    """Get current Fear & Greed Index (0-100) with classification."""
    return await sentiment_service.get_fear_greed_index()


@router.get("/fear-greed/history")
async def get_fear_greed_history(limit: int = Query(30, ge=1, le=365, description="Number of days of history")):
    """Get historical Fear & Greed Index values."""
    return await sentiment_service.get_fear_greed_history(limit=limit)


@router.get("/chain/{chain}/tokens")
async def get_chain_tokens(
    chain: str,
    currency: str = Query("usd", max_length=10, description="Fiat currency"),
):
    """Get top tokens on a specific blockchain (ethereum, bsc, polygon, etc.).

    Market data provided by [CoinLore](https://www.coinlore.com)."""
    if chain not in CHAIN_TOKEN_MAP:
        raise HTTPException(status_code=400, detail=f"Chain '{chain}' not supported. Use: {list(CHAIN_TOKEN_MAP.keys())}")
    token_ids = list(CHAIN_TOKEN_MAP[chain].values())
    return await market_service.get_coins_bulk(ids=token_ids, currency=currency)
