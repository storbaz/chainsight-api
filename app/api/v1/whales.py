from fastapi import APIRouter, Query, HTTPException
from app.services.whale_service import BITCOIN_PAUSED, whale_service
from app.services.chains import CHAINS

router = APIRouter(prefix="/whales", tags=["Whales"])


@router.get("/eth")
async def get_eth_large_transactions(
    min_value: float = Query(100, ge=1, description="Minimum amount in the chain's native coin (e.g. ETH)"),
    limit: int = Query(20, ge=1, le=100, description="Max results to return"),
):
    """Get the largest recent Ethereum transfers. `label` names the exchange when one of its known wallets takes part."""
    return await whale_service.get_whale_transactions(chain="ethereum", min_value=min_value, limit=limit)


@router.get("/chain/{chain}")
async def get_chain_whales(
    chain: str,
    min_value: float = Query(100, ge=1, description="Minimum amount in the chain's native coin (e.g. ETH)"),
    limit: int = Query(20, ge=1, le=100, description="Max results to return"),
):
    """Get the largest recent transfers of a chain's native coin, read from public nodes.

    `label` names the exchange when one of its known wallets takes part. Solana comes without amounts,
    and Bitcoin is paused."""
    if chain not in CHAINS:
        raise HTTPException(status_code=400, detail=f"Chain '{chain}' not supported. Use: {list(CHAINS.keys())}")
    if chain == "bitcoin":
        raise HTTPException(status_code=503, detail=BITCOIN_PAUSED)
    return await whale_service.get_whale_transactions(chain=chain, min_value=min_value, limit=limit)


@router.get("/gas")
async def get_gas_estimate(
    chain: str = Query("ethereum", description="Chain name or 'all' for all chains"),
):
    """Get current gas prices (low/average/fast) of Bitcoin and any EVM chain."""
    if chain == "all":
        return await whale_service.get_all_chains_gas()
    if chain not in CHAINS:
        raise HTTPException(status_code=400, detail=f"Chain '{chain}' not supported. Use: {list(CHAINS.keys())}")
    return await whale_service.get_gas_estimate(chain=chain)


@router.get("/chains")
async def list_chains():
    """List all supported chains with their native token symbols."""
    return [
        {"id": k, "name": v["name"], "symbol": v["symbol"]}
        for k, v in CHAINS.items()
    ]
