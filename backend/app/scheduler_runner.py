"""Standalone APScheduler (WITA Timezone) & Cross-Container Engine Coordinator."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.collectors.broksum_collector import run_eod_broksum_job
from app.collectors.ticker_sync import sync_master_tickers
from app.config import reload_runtime_config_from_dict, settings
from app.database import (
    AsyncSessionLocal,
    ensure_runtime_schema,
    prune_old_running_trade_partitions,
)
from app.models import SystemSetting
from app.redis_client import get_redis, publish_engine_command, publish_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s [SCHEDULER] %(levelname)s: %(message)s")
logger = logging.getLogger("scheduler_runner")

SCHEDULER_STATUS_KEY = "stockbit:scheduler:status"


async def _sync_runtime_config_from_db() -> None:
    try:
        async with AsyncSessionLocal() as session:
            saved = await session.get(SystemSetting, "runtime_config")
            if saved and isinstance(saved.value, dict):
                reload_runtime_config_from_dict(saved.value)
    except Exception as exc:
        logger.warning("Sinkronisasi runtime_config scheduler gagal: %s", exc)


async def scheduled_eod_with_readiness_retry() -> None:
    """
    Execute Job 2 (Daily EOD Broksum) starting at 18:30 WITA.
    If Stockbit has not released today's Broksum yet, automatically retry every
    `readiness_retry_minutes` up to `readiness_max_hour_wita`.
    """
    await _sync_runtime_config_from_db()
    tz = ZoneInfo(settings.timezone)
    while True:
        now_wita = datetime.now(tz)
        logger.info("Menjalankan pengecekan Job 2 EOD pada %s WITA...", now_wita.strftime("%H:%M:%S"))
        result = await run_eod_broksum_job(
            target_date=now_wita.date(),
            skip_readiness_probe=False,
            triggered_by="SCHEDULER_WITA",
            allow_simulation=False,
        )
        if result.get("status") != "DATA_NOT_READY":
            logger.info("Job 2 EOD selesai dengan status: %s", result.get("status"))
            return

        if now_wita.hour >= settings.broksum.readiness_max_hour_wita:
            await publish_event(
                "EOD_MAX_WAIT_EXCEEDED",
                f"Batas waktu tunggu EOD ({settings.broksum.readiness_max_hour_wita}:00 WITA) tercapai.",
                level="error",
            )
            return

        wait_min = settings.broksum.readiness_retry_minutes
        logger.info("Data EOD belum rilis; menjadwalkan cek ulang dalam %d menit...", wait_min)
        await asyncio.sleep(wait_min * 60)


async def scheduled_intraday_start() -> None:
    """Signal backend-api engine coordinator to start Orderbook & Running Trade streams."""
    await _sync_runtime_config_from_db()
    if settings.orderbook.auto_schedule_enabled:
        await publish_engine_command({"engine": "orderbook", "action": "start"})
    if settings.running_trade.auto_schedule_enabled:
        await publish_engine_command({"engine": "running_trade", "action": "start"})


async def scheduled_intraday_stop() -> None:
    """Signal backend-api engine coordinator to stop Orderbook & Running Trade streams."""
    await publish_engine_command({"engine": "orderbook", "action": "stop"})
    await publish_engine_command({"engine": "running_trade", "action": "stop"})


async def scheduled_rt_partition_prune() -> None:
    """Drop Running Trade partitions older than configured `retention_days`."""
    await _sync_runtime_config_from_db()
    today_wita = datetime.now(ZoneInfo(settings.timezone)).date()
    try:
        async with AsyncSessionLocal() as session:
            dropped = await prune_old_running_trade_partitions(
                session,
                retention_days=settings.running_trade.retention_days,
                reference_date=today_wita,
            )
        if dropped:
            await publish_event(
                "RUNNING_TRADE_PRUNED",
                f"Retensi otomatis menghapus {len(dropped)} partisi Running Trade (> {settings.running_trade.retention_days} hari).",
                level="info",
                payload={"dropped": dropped},
            )
    except Exception as exc:
        logger.warning("Gagal memangkas partisi Running Trade lama: %s", exc)


async def main() -> None:
    await ensure_runtime_schema()
    await _sync_runtime_config_from_db()

    tz = ZoneInfo(settings.timezone)
    scheduler = AsyncIOScheduler(timezone=tz)

    # 1. Master Ticker Sync every trading morning at 08:30 WITA
    scheduler.add_job(
        sync_master_tickers,
        CronTrigger(day_of_week="mon-fri", hour=8, minute=30, timezone=tz),
        kwargs={"triggered_by": "SCHEDULER_WITA"},
        id="daily_ticker_sync",
        replace_existing=True,
    )

    # 2. Running Trade Partition Retention Cleanup at 08:35 WITA
    scheduler.add_job(
        scheduled_rt_partition_prune,
        CronTrigger(day_of_week="mon-fri", hour=8, minute=35, timezone=tz),
        id="daily_rt_partition_prune",
        replace_existing=True,
    )

    # 3. Job 2: Daily Closing Broksum (default: 30 18 * * 1-5 -> 18:30 WITA)
    scheduler.add_job(
        scheduled_eod_with_readiness_retry,
        CronTrigger.from_crontab(settings.broksum.eod_cron_wita, timezone=tz),
        id="daily_broksum_eod",
        replace_existing=True,
    )

    # 4. IDX Intraday Sessions (WITA) — Mon-Thu (09:55-13:02 & 14:28-17:16)
    scheduler.add_job(
        scheduled_intraday_start,
        CronTrigger(day_of_week="mon-thu", hour=9, minute=55, timezone=tz),
        id="intraday_monthu_s1_start",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_intraday_stop,
        CronTrigger(day_of_week="mon-thu", hour=13, minute=2, timezone=tz),
        id="intraday_monthu_s1_stop",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_intraday_start,
        CronTrigger(day_of_week="mon-thu", hour=14, minute=28, timezone=tz),
        id="intraday_monthu_s2_start",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_intraday_stop,
        CronTrigger(day_of_week="mon-thu", hour=17, minute=16, timezone=tz),
        id="intraday_monthu_s2_stop",
        replace_existing=True,
    )

    # 5. IDX Intraday Sessions (WITA) — Friday (09:55-12:32 & 14:58-17:16)
    scheduler.add_job(
        scheduled_intraday_start,
        CronTrigger(day_of_week="fri", hour=9, minute=55, timezone=tz),
        id="intraday_fri_s1_start",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_intraday_stop,
        CronTrigger(day_of_week="fri", hour=12, minute=32, timezone=tz),
        id="intraday_fri_s1_stop",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_intraday_start,
        CronTrigger(day_of_week="fri", hour=14, minute=58, timezone=tz),
        id="intraday_fri_s2_start",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_intraday_stop,
        CronTrigger(day_of_week="fri", hour=17, minute=16, timezone=tz),
        id="intraday_fri_s2_stop",
        replace_existing=True,
    )

    scheduler.start()
    logger.info("Scheduler WITA aktif (%s). Menjalankan sinkronisasi ticker awal...", settings.timezone)

    try:
        await sync_master_tickers(triggered_by="BOOT_INIT")
    except Exception as exc:
        logger.warning("Sinkronisasi awal tertunda: %s", exc)

    r = get_redis()
    while True:
        try:
            jobs_info = [
                {
                    "id": j.id,
                    "next_run_time": j.next_run_time.isoformat() if j.next_run_time else None,
                }
                for j in scheduler.get_jobs()
            ]
            status_payload = {
                "alive": True,
                "timezone": settings.timezone,
                "eod_cron_wita": settings.broksum.eod_cron_wita,
                "updated_at": datetime.now(tz).isoformat(),
                "jobs": jobs_info,
            }
            await r.set(SCHEDULER_STATUS_KEY, json.dumps(status_payload), ex=45)
        except Exception as exc:
            logger.warning("Heartbeat scheduler gagal dikirim ke Redis: %s", exc)
        await asyncio.sleep(15)


if __name__ == "__main__":
    asyncio.run(main())
