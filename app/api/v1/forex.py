import httpx
from fastapi import APIRouter, HTTPException, Query

from app.services.forex_service import ForexError, forex_service

router = APIRouter(prefix="/forex", tags=["Forex"])


async def _answer(call):
    try:
        return await call
    except ForexError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail="Exchange rates are temporarily unavailable") from e


@router.get("/rates")
async def get_rates(
    base: str = Query("EUR", description="Base currency (EUR, USD, GBP, JPY, etc.)"),
    symbols: str = Query("", description="Comma-separated target currencies (e.g. 'USD,GBP,JPY')"),
):
    """Get latest exchange rates from ECB (European Central Bank)."""
    return await forex_service.get_latest_rates(base=base, symbols=symbols)


@router.get("/pairs")
async def get_pairs_overview():
    """Get the 13 major currency pairs with their latest ECB rate and the change from the previous one."""
    return await _answer(forex_service.get_pairs_overview())


@router.get("/history")
async def get_pair_history(
    symbol: str = Query(..., description="Currency pair (e.g. EUR/USD). Any pair of currencies published by the ECB"),
    range: str = Query("1mo", description="Time range: 1d, 5d, 1mo, 3mo, 6mo, 1y, 5y"),
    interval: str = Query("1d", description="Interval: 1d, 1wk, 1mo"),
):
    """Get historical closing rates of a currency pair. The ECB publishes one rate per working day."""
    return await _answer(forex_service.get_pair_history(symbol=symbol, range_=range, interval=interval))


@router.get("/overview")
async def get_market_overview():
    """Get a compact list of the major currency pairs with their latest change."""
    return await _answer(forex_service.get_market_overview())


@router.get("/search")
async def search_pairs(query: str = Query(..., min_length=1, description="Search query (e.g. 'EUR')")):
    """Search the major currency pairs by currency."""
    return await forex_service.search_pairs(query=query)


@router.get("/major")
async def get_major_forex():
    """Get only the 13 major forex pairs (EUR/USD, GBP/USD, USD/JPY, etc.)."""
    result = await _answer(forex_service.get_pairs_overview())
    return {"pairs": result["pairs"], "total": result["total"]}
