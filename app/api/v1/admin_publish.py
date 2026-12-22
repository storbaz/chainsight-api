from fastapi import APIRouter, Depends
from app.auth import require_admin
from app.services.devto_service import publish_next as devto_publish

router = APIRouter(
    prefix="/admin",
    tags=["Admin"],
    dependencies=[Depends(require_admin)],
    include_in_schema=False,
)


@router.post("/publish-devto")
async def trigger_devto_publish():
    return await devto_publish()


@router.get("/publish-devto")
async def trigger_devto_publish_get():
    return await devto_publish()
