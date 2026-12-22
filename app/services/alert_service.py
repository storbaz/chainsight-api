import asyncio
import ipaddress
import logging
import secrets
import socket
import time
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.services.alert_store import AlertStore
from app.services.chains import CHAINS
from app.services.whale_service import whale_service

logger = logging.getLogger(__name__)
http_client = httpx.AsyncClient(timeout=10)

# Solana transactions come without an amount, so a threshold cannot be applied.
ALERT_CHAINS = [c for c in CHAINS if c != "solana"]
ALERT_TYPES = ["whale_transfer"]
MAX_ALERTS_PER_USER = 20
MAX_TX_AGE = 24 * 3600


async def is_public_url(url: str) -> bool:
    """Reject URLs that would make the server call internal addresses (SSRF)."""
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        infos = await asyncio.get_running_loop().getaddrinfo(
            parts.hostname, parts.port or 443, type=socket.SOCK_STREAM
        )
        ips = [ipaddress.ip_address(info[4][0]) for info in infos]
    except (ValueError, OSError):
        return False
    ips = [getattr(ip, "ipv4_mapped", None) or ip for ip in ips]
    return bool(ips) and all(ip.is_global and not ip.is_multicast for ip in ips)


def _public(alert: dict) -> dict:
    return {k: v for k, v in alert.items() if k != "owner"}


def _timestamp(tx: dict) -> int:
    try:
        return int(tx.get("timestamp") or 0)
    except ValueError:
        return 0


class AlertService:

    def __init__(self):
        self._store: AlertStore | None = None

    @property
    def enabled(self) -> bool:
        return bool(settings.DATABASE_URL)

    @property
    def store(self) -> AlertStore:
        if self._store is None:
            self._store = AlertStore(settings.DATABASE_URL)
        return self._store

    async def create_alert(
        self, owner: str, webhook_url: str, alert_type: str, threshold: float, chain: str, label: str
    ) -> dict | None:
        alert = {
            "id": f"alert_{secrets.token_hex(8)}",
            "owner": owner,
            "webhook_url": webhook_url,
            "alert_type": alert_type,
            "threshold": threshold,
            "chain": chain,
            "label": label,
            "active": True,
            "created_at": int(time.time()),
            "trigger_count": 0,
        }
        if not await self.store.create(alert, MAX_ALERTS_PER_USER):
            return None
        return _public(alert)

    async def list_alerts(self, owner: str) -> list[dict]:
        return [_public(a) for a in await self.store.list_for(owner)]

    async def delete_alert(self, alert_id: str, owner: str) -> bool:
        return await self.store.delete(alert_id, owner)

    async def toggle_alert(self, alert_id: str, owner: str) -> dict | None:
        alert = await self.store.toggle(alert_id, owner)
        return _public(alert) if alert else None

    async def check_and_trigger(self) -> int:
        """Send every new matching transaction to its webhooks. Returns how many were delivered."""
        active, delivered = await self.store.snapshot()
        sent = 0
        for chain in {a["chain"] for a in active}:
            txs = await whale_service.get_whale_transactions(chain=chain, min_value=1, limit=100)
            for alert in active:
                if alert["chain"] == chain:
                    sent += await self._notify(alert, txs, delivered)
        return sent

    async def _notify(self, alert: dict, txs: list[dict], delivered: set[tuple[str, str]]) -> int:
        symbol = CHAINS[alert["chain"]]["symbol"]
        oldest = max(alert["created_at"], int(time.time()) - MAX_TX_AGE)
        pending = {
            tx["hash"]: tx for tx in txs
            if tx.get("hash")
            and tx.get("token_symbol") == symbol
            and tx.get("value", 0) >= alert["threshold"]
            and _timestamp(tx) >= oldest
            and (alert["id"], tx["hash"]) not in delivered
        }
        # Re-checked here because DNS may have changed since creation.
        if not pending or not await is_public_url(alert["webhook_url"]):
            return 0
        sent = 0
        for tx_hash, tx in pending.items():
            payload = {
                "alert_id": alert["id"],
                "type": alert["alert_type"],
                "threshold": alert["threshold"],
                "transaction": tx,
                "label": alert["label"],
            }
            try:
                resp = await http_client.post(alert["webhook_url"], json=payload, timeout=5)
            except httpx.HTTPError:
                break
            if resp.status_code >= 300:
                break  # Retried on the next run.
            await self.store.record_delivery(alert["id"], tx_hash, keep_seconds=2 * MAX_TX_AGE)
            sent += 1
        return sent


alert_service = AlertService()
