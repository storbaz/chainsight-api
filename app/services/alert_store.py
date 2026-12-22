import ssl
import time
import uuid

from sqlalchemy import (
    BigInteger, Boolean, Column, Float, Integer, MetaData, String, Table, delete, func, insert, select, update,
)
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

metadata = MetaData()

alerts = Table(
    "alerts", metadata,
    Column("id", String(40), primary_key=True),
    Column("owner", String(200), nullable=False, index=True),
    Column("webhook_url", String(2048), nullable=False),
    Column("alert_type", String(40), nullable=False),
    Column("threshold", Float, nullable=False),
    Column("chain", String(40), nullable=False),
    Column("label", String(200), nullable=False),
    Column("active", Boolean, nullable=False),
    Column("created_at", BigInteger, nullable=False),
    Column("trigger_count", Integer, nullable=False),
)

deliveries = Table(
    "alert_deliveries", metadata,
    Column("alert_id", String(40), primary_key=True),
    Column("tx_hash", String(120), primary_key=True),
    Column("delivered_at", BigInteger, nullable=False, index=True),
)

# The monitor runs every few minutes. Reading from memory between refreshes lets
# a serverless database go idle instead of using up its free compute hours.
SNAPSHOT_TTL = 3600


def _build_engine(url: str) -> AsyncEngine:
    parsed = make_url(url)
    if parsed.get_backend_name() not in ("postgresql", "postgres"):
        return create_async_engine(parsed, poolclass=NullPool)
    # asyncpg does not understand libpq options such as sslmode or channel_binding.
    sslmode = parsed.query.get("sslmode")
    connect_args = {
        "timeout": 15,
        # Required by transaction poolers such as Neon's "-pooler" hosts.
        "statement_cache_size": 0,
        "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
    }
    if sslmode in ("require", "verify-ca", "verify-full"):
        connect_args["ssl"] = ssl.create_default_context()
    parsed = parsed.set(drivername="postgresql+asyncpg", query={})
    return create_async_engine(parsed, poolclass=NullPool, connect_args=connect_args, hide_parameters=True)


class AlertStore:

    def __init__(self, url: str):
        self._engine = _build_engine(url)
        self._ready = False
        self._snapshot: tuple[list[dict], set[tuple[str, str]]] | None = None
        self._snapshot_at = 0.0

    async def _prepare(self) -> None:
        if not self._ready:
            async with self._engine.begin() as conn:
                await conn.run_sync(metadata.create_all)
            self._ready = True

    async def create(self, alert: dict, max_per_owner: int) -> bool:
        await self._prepare()
        async with self._engine.begin() as conn:
            count = await conn.scalar(
                select(func.count()).select_from(alerts).where(alerts.c.owner == alert["owner"])
            )
            if count >= max_per_owner:
                return False
            await conn.execute(insert(alerts).values(**alert))
        self._snapshot = None
        return True

    async def list_for(self, owner: str) -> list[dict]:
        await self._prepare()
        async with self._engine.connect() as conn:
            rows = await conn.execute(
                select(alerts).where(alerts.c.owner == owner).order_by(alerts.c.created_at, alerts.c.id)
            )
            return [dict(r) for r in rows.mappings()]

    async def delete(self, alert_id: str, owner: str) -> bool:
        await self._prepare()
        async with self._engine.begin() as conn:
            result = await conn.execute(
                delete(alerts).where(alerts.c.id == alert_id, alerts.c.owner == owner)
            )
            if not result.rowcount:
                return False
            await conn.execute(delete(deliveries).where(deliveries.c.alert_id == alert_id))
        self._snapshot = None
        return True

    async def toggle(self, alert_id: str, owner: str) -> dict | None:
        await self._prepare()
        mine = (alerts.c.id == alert_id, alerts.c.owner == owner)
        async with self._engine.begin() as conn:
            await conn.execute(update(alerts).where(*mine).values(active=~alerts.c.active))
            row = (await conn.execute(select(alerts).where(*mine))).mappings().first()
        self._snapshot = None
        return dict(row) if row else None

    async def snapshot(self) -> tuple[list[dict], set[tuple[str, str]]]:
        """Active alerts and the (alert_id, tx_hash) pairs already delivered."""
        if self._snapshot is None or time.monotonic() - self._snapshot_at > SNAPSHOT_TTL:
            await self._prepare()
            async with self._engine.connect() as conn:
                active = await conn.execute(select(alerts).where(alerts.c.active))
                active = [dict(r) for r in active.mappings()]
                done = await conn.execute(select(deliveries.c.alert_id, deliveries.c.tx_hash))
                done = {(r.alert_id, r.tx_hash) for r in done}
            self._snapshot = (active, done)
            self._snapshot_at = time.monotonic()
        return self._snapshot

    async def record_delivery(self, alert_id: str, tx_hash: str, keep_seconds: int) -> None:
        now = int(time.time())
        if self._snapshot:
            self._snapshot[1].add((alert_id, tx_hash))
        try:
            async with self._engine.begin() as conn:
                await conn.execute(insert(deliveries).values(alert_id=alert_id, tx_hash=tx_hash, delivered_at=now))
                await conn.execute(
                    update(alerts).where(alerts.c.id == alert_id).values(trigger_count=alerts.c.trigger_count + 1)
                )
                await conn.execute(delete(deliveries).where(deliveries.c.delivered_at < now - keep_seconds))
        except IntegrityError:
            pass  # Another instance recorded it first, which can happen during a deploy.
