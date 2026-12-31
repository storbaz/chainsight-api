import secrets

from fastapi import Header, HTTPException

from app.config import settings


def came_through_rapidapi(headers) -> bool:
    return bool(settings.RAPIDAPI_PROXY_SECRET) and _matches(
        headers.get("x-rapidapi-proxy-secret"), settings.RAPIDAPI_PROXY_SECRET
    )


def _matches(provided: str | None, expected: str) -> bool:
    return bool(provided) and secrets.compare_digest(provided.encode(), expected.encode())


async def require_admin(x_admin_key: str | None = Header(None)) -> None:
    if not settings.ADMIN_API_KEY:
        raise HTTPException(status_code=503, detail="Admin endpoints are disabled")
    if not _matches(x_admin_key, settings.ADMIN_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing admin key")


async def rapidapi_user(
    x_rapidapi_proxy_secret: str | None = Header(None, include_in_schema=False),
    x_rapidapi_user: str | None = Header(None, include_in_schema=False),
) -> str:
    # X-RapidAPI-User can be forged by calling the origin directly, so it is only
    # trusted when the proxy secret proves the request came through RapidAPI.
    if not settings.RAPIDAPI_PROXY_SECRET:
        raise HTTPException(status_code=503, detail="Webhook alerts are temporarily unavailable")
    if not _matches(x_rapidapi_proxy_secret, settings.RAPIDAPI_PROXY_SECRET) or not x_rapidapi_user:
        raise HTTPException(status_code=403, detail="Webhook alerts are only available through RapidAPI")
    return x_rapidapi_user
