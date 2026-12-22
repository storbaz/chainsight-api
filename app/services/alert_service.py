import json
import asyncio
import ipaddress
import secrets
import socket
import httpx
from pathlib import Path
from urllib.parse import urlsplit

ALERTS_FILE = Path(__file__).parent.parent.parent / "data" / "alerts.json"
http_client = httpx.AsyncClient(timeout=10)


def _load_alerts() -> list[dict]:
    try:
        if ALERTS_FILE.exists():
            return json.loads(ALERTS_FILE.read_text())
    except Exception:
        pass
    return []


def _save_alerts(alerts: list[dict]):
    ALERTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ALERTS_FILE.write_text(json.dumps(alerts, indent=2))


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


class AlertService:

    def create_alert(
        self,
        owner: str,
        webhook_url: str,
        alert_type: str,
        threshold: float = 100,
        chain: str = "ethereum",
        label: str = "",
    ) -> dict:
        alerts = _load_alerts()
        alert_id = f"alert_{secrets.token_hex(8)}"
        alert = {
            "id": alert_id,
            "owner": owner,
            "webhook_url": webhook_url,
            "alert_type": alert_type,
            "threshold": threshold,
            "chain": chain,
            "label": label,
            "active": True,
            "created_at": str(asyncio.get_event_loop().time()),
            "trigger_count": 0,
        }
        alerts.append(alert)
        _save_alerts(alerts)
        return _public(alert)

    def list_alerts(self, owner: str) -> list[dict]:
        return [_public(a) for a in _load_alerts() if a.get("owner") == owner]

    def delete_alert(self, alert_id: str, owner: str) -> bool:
        alerts = _load_alerts()
        before = len(alerts)
        alerts = [a for a in alerts if a["id"] != alert_id or a.get("owner") != owner]
        if len(alerts) < before:
            _save_alerts(alerts)
            return True
        return False

    def toggle_alert(self, alert_id: str, owner: str) -> dict | None:
        alerts = _load_alerts()
        for a in alerts:
            if a["id"] == alert_id and a.get("owner") == owner:
                a["active"] = not a["active"]
                _save_alerts(alerts)
                return _public(a)
        return None

    async def check_and_trigger(self, transactions: list[dict], alerts: list[dict] | None = None):
        if alerts is None:
            alerts = _load_alerts()

        active = [a for a in alerts if a.get("active") and a.get("alert_type") == "whale_transfer"]
        if not active:
            return

        triggered = []
        for tx in transactions:
            if isinstance(tx, dict) and "value" in tx:
                value = tx["value"]
                for alert in active:
                    if value >= alert.get("threshold", 100):
                        payload = {
                            "alert_id": alert["id"],
                            "type": "whale_transfer",
                            "threshold": alert["threshold"],
                            "transaction": tx,
                            "label": alert.get("label", ""),
                        }
                        # Re-checked here because DNS may have changed since creation.
                        if not await is_public_url(alert["webhook_url"]):
                            continue
                        try:
                            resp = await http_client.post(
                                alert["webhook_url"],
                                json=payload,
                                timeout=5,
                            )
                            if resp.status_code < 300:
                                triggered.append(alert["id"])
                                alerts_list = _load_alerts()
                                for a in alerts_list:
                                    if a["id"] == alert["id"]:
                                        a["trigger_count"] = a.get("trigger_count", 0) + 1
                                _save_alerts(alerts_list)
                        except Exception:
                            pass
        return triggered


alert_service = AlertService()
