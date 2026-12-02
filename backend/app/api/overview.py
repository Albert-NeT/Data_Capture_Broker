"""Overview KPIs, 14-day Job & Capture Chart Metrics, and Recent Live Events."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.jwt_manager import get_jwt_status
from app.collectors.orderbook_collector import orderbook_engine
from app.collectors.running_trade_collector import running_trade_engine
from app.config import settings
from app.database import get_db, list_orderbook_tables, list_running_trade_partitions
from app.models import BrokerSummaryDaily, BrokerSummaryMeta, JobRun, Ticker
from app.redis_client import get_recent_events, get_redis
from app.scheduler_runner import SCHEDULER_STATUS_KEY

router = APIRouter(prefix="/api/overview", tags=["Overview"])


@router.get("")
async def get_overview_dashboard(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    jwt_info = await get_jwt_status()

    total_tickers = await session.scalar(
        select(func.count()).select_from(Ticker).where(Ticker.is_active.is_(True))
    ) or 0
    watchlist_count = await session.scalar(
        select(func.count()).select_from(Ticker).where(Ticker.track_orderbook.is_(True))
    ) or 0
    rt_watchlist_count = await session.scalar(
        select(func.count()).select_from(Ticker).where(Ticker.track_running_trade.is_(True))
    ) or 0
    total_broksum_rows = await session.scalar(
        select(func.count()).select_from(BrokerSummaryDaily)
    ) or 0
    distinct_broksum_days = await session.scalar(
        select(func.count(func.distinct(BrokerSummaryMeta.trade_date)))
    ) or 0

    latest_eod_job = await session.scalar(
        select(JobRun)
        .where(JobRun.job_type.in_(["BROKSUM_EOD", "BROKSUM_HISTORICAL"]))
        .order_by(JobRun.started_at.desc())
        .limit(1)
    )

    ob_tables = await list_orderbook_tables(session)
    total_ob_rows = sum(t["row_count"] for t in ob_tables)
    rt_partitions = await list_running_trade_partitions(session)
    total_rt_rows = sum(p["row_count"] for p in rt_partitions)

    # 14-day capture trend for ApexCharts
    since_date = date.today() - timedelta(days=14)
    trend_sql = text(
        """
        SELECT
            trade_date::text AS trade_date,
            COUNT(DISTINCT ticker)::int AS tickers_captured,
            COUNT(*)::int AS broker_rows
        FROM public.broker_summary_daily
        WHERE trade_date >= :since
        GROUP BY trade_date
        ORDER BY trade_date ASC
        """
    )
    trend_rows = (await session.execute(trend_sql, {"since": since_date})).mappings().all()

    r = get_redis()
    sched_raw = await r.get(SCHEDULER_STATUS_KEY)
    scheduler_status = json.loads(sched_raw) if sched_raw else {"alive": False, "jobs": []}
    recent_events = await get_recent_events(limit=25)

    return {
        "jwt": jwt_info,
        "kpis": {
            "active_tickers": int(total_tickers),
            "orderbook_watchlist": int(watchlist_count),
            "running_trade_watchlist": int(rt_watchlist_count),
            "total_broksum_rows": int(total_broksum_rows),
            "distinct_trading_days": int(distinct_broksum_days),
            "orderbook_tables_count": len(ob_tables),
            "total_orderbook_snapshots": int(total_ob_rows),
            "running_trade_partitions_count": len(rt_partitions),
            "total_running_trades": int(total_rt_rows),
            "orderbook_max_levels": settings.orderbook.max_levels,
            "worker_concurrency": settings.workers.broksum_concurrency,
        },
        "latest_job": {
            "id": str(latest_eod_job.id),
            "job_type": latest_eod_job.job_type,
            "status": latest_eod_job.status,
            "total_tasks": latest_eod_job.total_tasks,
            "success_tasks": latest_eod_job.success_tasks,
            "empty_tasks": latest_eod_job.empty_tasks,
            "failed_tasks": latest_eod_job.failed_tasks,
            "started_at": latest_eod_job.started_at.isoformat(),
            "finished_at": latest_eod_job.finished_at.isoformat() if latest_eod_job.finished_at else None,
        }
        if latest_eod_job
        else None,
        "orderbook_engine": orderbook_engine.get_runtime_stats(),
        "running_trade_engine": running_trade_engine.get_runtime_stats(),
        "scheduler": scheduler_status,
        "daily_trend": [dict(r) for r in trend_rows],
        "recent_events": recent_events,
    }
