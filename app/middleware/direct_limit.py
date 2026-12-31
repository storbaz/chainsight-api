import ipaddress
from datetime import datetime, timezone

from cachetools import TTLCache
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.auth import came_through_rapidapi
from app.config import settings

_calls = TTLCache(maxsize=50_000, ttl=86400)


def _caller(request: Request) -> str:
    # Render sits behind Cloudflare, which sets this header itself; X-Forwarded-For can be forged.
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "")
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return "unknown"
    # One IPv6 customer usually owns a whole /64.
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if address.version == 6 else ip


class DirectLimitMiddleware(BaseHTTPMiddleware):
    """Limits whoever calls the origin directly; RapidAPI already applies the plan of its customers."""

    async def dispatch(self, request: Request, call_next):
        # Without the secret, RapidAPI customers cannot be told apart and would share one limit.
        if (
            not request.url.path.startswith("/v1/")
            or not settings.RAPIDAPI_PROXY_SECRET
            or came_through_rapidapi(request.headers)
        ):
            return await call_next(request)

        caller, now = _caller(request), datetime.now(timezone.utc)
        limits = {
            (caller, now.strftime("%Y-%m-%d %H:%M")): settings.DIRECT_LIMIT_PER_MINUTE,
            (caller, now.strftime("%Y-%m-%d")): settings.DIRECT_LIMIT_PER_DAY,
        }
        if any(_calls.get(key, 0) >= limit for key, limit in limits.items()):
            return JSONResponse(status_code=429, content={
                "detail": "Too many requests. Higher limits: https://rapidapi.com/storbaz/api/chainsight"
            })
        for key in limits:
            _calls[key] = _calls.get(key, 0) + 1
        return await call_next(request)
