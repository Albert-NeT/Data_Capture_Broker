"""FastAPI Main Application Entrypoint."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from typing import AsyncGenerator
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth_routes import router as auth_router
from app.api.broksum import router as broksum_router
from app.api.jobs import router as jobs_router
from app.api.orderbook import router as orderbook_router
from app.api.overview import router as overview_router
from app.api.running_trade import router as running_trade_router
from app.api.settings_routes import router as settings_router
from app.api.ws import router as ws_router
from app.auth.jwt_manager import store_jwt_token
from app.collectors.orderbook_collector import orderbook_engine
from app.collectors.running_trade_collector import running_trade_engine
from app.collectors.stockbit_client import stockbit_client
from app.config import reload_runtime_config_from_dict, settings
from app.database import (
    AsyncSessionLocal,
    engine,
    ensure_runtime_schema,
    prune_old_running_trade_partitions,
)
from app.models import SystemSetting
from app.redis_client import ENGINE_CMD_CHANNEL, get_redis, publish_event

logger = logging.getLogger("backend_main")


async def _reload_settings_from_db() -> None:
    try:
        async with AsyncSessionLocal() as session:
            saved = await session.get(SystemSetting, "runtime_config")
            if saved and isinstance(saved.value, dict):
                reload_runtime_config_from_dict(saved.value)
    except Exception as exc:
        logger.warning("Gagal memuat runtime_config dari DB: %s", exc)


async def _handle_engine_command(cmd: dict) -> None:
    action = str(cmd.get("action") or "").lower()
    target = str(cmd.get("engine") or "").lower()

    if action == "reload_settings":
        await _reload_settings_from_db()
        return

    if action == "prune_rt_partitions":
        await _reload_settings_from_db()
        today_wita = datetime.now(ZoneInfo(settings.timezone)).date()
        async with AsyncSessionLocal() as session:
            dropped = await prune_old_running_trade_partitions(
                session,
                retention_days=settings.running_trade.retention_days,
                reference_date=today_wita,
            )
        if dropped:
            await publish_event(
                "RUNNING_TRADE_PRUNED",
                f"Retensi otomatis menghapus {len(dropped)} partisi Running Trade lama.",
                level="info",
                payload={"dropped": dropped},
            )
        return

    if target == "orderbook":
        if action == "start" and settings.orderbook.auto_schedule_enabled:
            await orderbook_engine.start(
                max_levels=settings.orderbook.max_levels,
                allow_simulation=False,
            )
        elif action == "stop" and orderbook_engine.is_running:
            await orderbook_engine.stop()
    elif target == "running_trade":
        if action == "start" and settings.running_trade.auto_schedule_enabled:
            await running_trade_engine.start(allow_simulation=False)
        elif action == "stop" and running_trade_engine.is_running:
            await running_trade_engine.stop()


async def _engine_command_listener() -> None:
    while True:
        pubsub = None
        try:
            r = get_redis()
            pubsub = r.pubsub()
            await pubsub.subscribe(ENGINE_CMD_CHANNEL)
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2.0)
                if msg and msg.get("data"):
                    try:
                        cmd = json.loads(str(msg["data"]))
                        if isinstance(cmd, dict):
                            await _handle_engine_command(cmd)
                    except Exception as exc:
                        logger.warning("Gagal memproses command engine: %s", exc)
                else:
                    await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Listener command Redis terputus (%s), reconnect...", exc)
            await asyncio.sleep(2.0)
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(ENGINE_CMD_CHANNEL)
                    await pubsub.close()
                except Exception:
                    pass


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    # Idempotent runtime DDL migration (keeps existing pg_data intact)
    try:
        await ensure_runtime_schema()
    except Exception as exc:
        logger.warning("Migrasi skema runtime tertunda: %s", exc)

    # Restore runtime config from DB if previously updated via UI
    try:
        async with AsyncSessionLocal() as session:
            saved = await session.get(SystemSetting, "runtime_config")
            if saved and isinstance(saved.value, dict):
                reload_runtime_config_from_dict(saved.value)

            if settings.initial_jwt:
                try:
                    await store_jwt_token(session, settings.initial_jwt, source="ENV_INIT")
                except Exception:
                    pass
    except Exception:
        pass

    cmd_task = asyncio.create_task(_engine_command_listener())
    yield

    cmd_task.cancel()
    try:
        await cmd_task
    except asyncio.CancelledError:
        pass
    await running_trade_engine.stop()
    await orderbook_engine.stop()
    await stockbit_client.close()
    await engine.dispose()


app = FastAPI(
    title="Stockbit IDX Data Capture API",
    description="Broker Summary Multi-Worker & Dynamic Orderbook Capture Engine",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(overview_router)
app.include_router(broksum_router)
app.include_router(orderbook_router)
app.include_router(running_trade_router)
app.include_router(jobs_router)
app.include_router(auth_router)
app.include_router(settings_router)
app.include_router(ws_router)


@app.get("/api/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "healthy", "timezone": settings.timezone}
