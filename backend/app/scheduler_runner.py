"""Standalone APScheduler (WITA Timezone) & Background Worker Coordinator."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.collectors.broksum_collector import run_eod_broksum_job
from app.collectors.orderbook_collector import orderbook_engine
from app.collectors.ticker_sync import sync_master_tickers
from app.config import settings
from app.redis_client import get_redis, publish_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s [SCHEDULER] %(levelname)s: %(message)s")
logger = logging.getLogger("scheduler_runner")

SCHEDULER_STATUS_KEY = "stockbit:scheduler:status"


async def scheduled_eod_with_readiness_retry() -> None:
    """
    Execute Job 2 (Daily EOD Broksum) starting at 18:30 WITA.
    If Stockbit has not released today's Broksum yet, automatically retry every
    `readiness_retry_minutes` up to `readiness_max_hour_wita`.
    """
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


async def scheduled_orderbook_start() -> None:
    if settings.orderbook.auto_schedule_enabled:
        await orderbook_engine.start(max_levels=settings.orderbook.max_levels, allow_simulation=False)


async def scheduled_orderbook_stop() -> None:
    if orderbook_engine.is_running:
        await orderbook_engine.stop()


async def main() -> None:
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

    # 2. Job 2: Daily Closing Broksum (default: 30 18 * * 1-5 -> 18:30 WITA)
    scheduler.add_job(
        scheduled_eod_with_readiness_retry,
        CronTrigger.from_crontab(settings.broksum.eod_cron_wita, timezone=tz),
        id="daily_broksum_eod",
        replace_existing=True,
    )

    # 3. Orderbook Intraday Sessions (WITA: 10:00-13:00 & 14:30-17:15)
    scheduler.add_job(
        scheduled_orderbook_start,
        CronTrigger(day_of_week="mon-fri", hour=10, minute=0, timezone=tz),
        id="ob_session1_start",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_orderbook_stop,
        CronTrigger(day_of_week="mon-fri", hour=13, minute=0, timezone=tz),
        id="ob_session1_stop",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_orderbook_start,
        CronTrigger(day_of_week="mon-fri", hour=14, minute=30, timezone=tz),
        id="ob_session2_start",
        replace_existing=True,
    )
    scheduler.add_job(
        scheduled_orderbook_stop,
        CronTrigger(day_of_week="mon-fri", hour=17, minute=15, timezone=tz),
        id="ob_session2_stop",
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
