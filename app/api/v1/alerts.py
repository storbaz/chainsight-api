from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from app.auth import rapidapi_user
from app.services.alert_service import alert_service, is_public_url

router = APIRouter(prefix="/alerts", tags=["Alerts"])


class CreateAlertRequest(BaseModel):
    webhook_url: str
    alert_type: str = "whale_transfer"
    threshold: float = 100
    chain: str = "ethereum"
    label: str = ""


@router.post("/webhook")
async def create_webhook_alert(body: CreateAlertRequest, owner: str = Depends(rapidapi_user)):
    if not await is_public_url(body.webhook_url):
        raise HTTPException(status_code=400, detail="webhook_url must be a public http(s) URL")
    if body.threshold < 1:
        raise HTTPException(status_code=400, detail="threshold must be >= 1")
    return alert_service.create_alert(
        owner=owner,
        webhook_url=body.webhook_url,
        alert_type=body.alert_type,
        threshold=body.threshold,
        chain=body.chain,
        label=body.label,
    )


@router.get("/webhook")
async def list_webhook_alerts(owner: str = Depends(rapidapi_user)):
    return alert_service.list_alerts(owner)


@router.delete("/webhook/{alert_id}")
async def delete_webhook_alert(alert_id: str, owner: str = Depends(rapidapi_user)):
    if alert_service.delete_alert(alert_id, owner):
        return {"deleted": True, "alert_id": alert_id}
    raise HTTPException(status_code=404, detail="Alert not found")


@router.patch("/webhook/{alert_id}/toggle")
async def toggle_webhook_alert(alert_id: str, owner: str = Depends(rapidapi_user)):
    result = alert_service.toggle_alert(alert_id, owner)
    if result:
        return result
    raise HTTPException(status_code=404, detail="Alert not found")
