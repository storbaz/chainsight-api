import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from app.auth import rapidapi_user
from app.services.alert_service import (
    ALERT_CHAINS, ALERT_TYPES, MAX_ALERTS_PER_USER, alert_service, is_public_url,
)

logger = logging.getLogger(__name__)


async def require_storage():
    unavailable = HTTPException(status_code=503, detail="Webhook alerts are temporarily unavailable")
    if not alert_service.enabled:
        raise unavailable
    try:
        yield
    except (SQLAlchemyError, OSError) as exc:
        logger.error("Alert storage failed: %s", type(exc).__name__)
        raise unavailable from exc


router = APIRouter(prefix="/alerts", tags=["Alerts"])
storage = [Depends(require_storage)]


class CreateAlertRequest(BaseModel):
    webhook_url: str = Field(max_length=2048, description="Public http(s) URL that receives a POST per transaction")
    alert_type: str = Field("whale_transfer", description="Only whale_transfer is supported")
    threshold: float = Field(100, allow_inf_nan=False, description="Minimum amount in the chain's native coin (e.g. ETH, BTC)")
    chain: str = Field("ethereum", description=f"One of: {', '.join(ALERT_CHAINS)}")
    label: str = Field("", max_length=200)


@router.post("/webhook", dependencies=storage)
async def create_webhook_alert(body: CreateAlertRequest, owner: str = Depends(rapidapi_user)):
    """Create a webhook that is called for each new transfer of a major exchange wallet above the threshold."""
    if body.alert_type not in ALERT_TYPES:
        raise HTTPException(status_code=400, detail=f"alert_type must be one of {ALERT_TYPES}")
    if body.chain not in ALERT_CHAINS:
        raise HTTPException(status_code=400, detail=f"chain must be one of {ALERT_CHAINS}")
    if not body.threshold >= 1:
        raise HTTPException(status_code=400, detail="threshold must be >= 1")
    if not await is_public_url(body.webhook_url):
        raise HTTPException(status_code=400, detail="webhook_url must be a public http(s) URL")
    alert = await alert_service.create_alert(owner=owner, **body.model_dump())
    if alert is None:
        raise HTTPException(status_code=409, detail=f"Limit of {MAX_ALERTS_PER_USER} alerts reached")
    return alert


@router.get("/webhook", dependencies=storage)
async def list_webhook_alerts(owner: str = Depends(rapidapi_user)):
    """List your webhook alerts."""
    return await alert_service.list_alerts(owner)


@router.delete("/webhook/{alert_id}", dependencies=storage)
async def delete_webhook_alert(alert_id: str, owner: str = Depends(rapidapi_user)):
    """Delete one of your webhook alerts."""
    if await alert_service.delete_alert(alert_id, owner):
        return {"deleted": True, "alert_id": alert_id}
    raise HTTPException(status_code=404, detail="Alert not found")


@router.patch("/webhook/{alert_id}/toggle", dependencies=storage)
async def toggle_webhook_alert(alert_id: str, owner: str = Depends(rapidapi_user)):
    """Pause or resume one of your webhook alerts."""
    result = await alert_service.toggle_alert(alert_id, owner)
    if result:
        return result
    raise HTTPException(status_code=404, detail="Alert not found")
