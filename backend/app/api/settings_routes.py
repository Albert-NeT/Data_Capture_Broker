"""Dynamic System Settings API synced with config.yaml and PostgreSQL `system_settings`."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import save_config_yaml, settings
from app.database import get_db
from app.models import SystemSetting
from app.redis_client import publish_engine_command, publish_event
from app.schemas import SettingsUpdateRequest

router = APIRouter(prefix="/api/settings", tags=["System Settings"])


@router.get("")
async def get_current_settings() -> dict[str, Any]:
    return settings.model_dump()


@router.put("")
async def update_system_settings(
    req: SettingsUpdateRequest,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if req.default_historical_days is not None:
        settings.broksum.default_historical_days = req.default_historical_days
    if req.eod_cron_wita is not None:
        settings.broksum.eod_cron_wita = req.eod_cron_wita.strip()
    if req.retention_mode is not None:
        settings.broksum.retention_mode = req.retention_mode
    if req.orderbook_max_levels is not None:
        settings.orderbook.max_levels = req.orderbook_max_levels
    if req.orderbook_poll_interval_sec is not None:
        settings.orderbook.poll_interval_sec = req.orderbook_poll_interval_sec
    if req.orderbook_deduplicate is not None:
        settings.orderbook.deduplicate_unchanged = req.orderbook_deduplicate
    if req.orderbook_scope is not None:
        settings.orderbook.scope = req.orderbook_scope
    if req.running_trade_poll_interval_sec is not None:
        settings.running_trade.poll_interval_sec = req.running_trade_poll_interval_sec
    if req.running_trade_scope is not None:
        settings.running_trade.scope = req.running_trade_scope
    if req.running_trade_min_lot is not None:
        settings.running_trade.min_lot = req.running_trade_min_lot
    if req.running_trade_retention_days is not None:
        settings.running_trade.retention_days = req.running_trade_retention_days
    if req.running_trade_max_rps is not None:
        settings.running_trade.max_rps = req.running_trade_max_rps
    if req.broksum_concurrency is not None:
        settings.workers.broksum_concurrency = req.broksum_concurrency
    if req.orderbook_concurrency is not None:
        settings.workers.orderbook_concurrency = req.orderbook_concurrency
    if req.max_requests_per_second is not None:
        settings.stockbit.rate_limit.max_requests_per_second = req.max_requests_per_second

    # Persist to config.yaml + PostgreSQL system_settings
    save_config_yaml(settings)
    dumped = settings.model_dump()

    stmt = pg_insert(SystemSetting).values(
        key="runtime_config",
        value=dumped,
        description="Synchronized runtime configuration from UI & config.yaml",
        updated_at=datetime.now(timezone.utc),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[SystemSetting.key],
        set_={
            "value": dumped,
            "updated_at": datetime.now(timezone.utc),
        },
    )
    await session.execute(stmt)
    await session.commit()

    await publish_engine_command({"action": "reload_settings"})
    await publish_event(
        "SETTINGS_UPDATED",
        f"Konfigurasi diperbarui (Orderbook Depth: {settings.orderbook.max_levels} baris, "
        f"RT Min Lot: {settings.running_trade.min_lot}, Historis: {settings.broksum.default_historical_days} hari).",
        level="info",
        payload=dumped,
    )
    return {"ok": True, "settings": dumped}
