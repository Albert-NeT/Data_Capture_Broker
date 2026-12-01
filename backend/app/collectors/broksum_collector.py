"""Multi-Worker Broker Summary Engine: Job 1 (Historical x Days), Job 2 (Daily EOD + Readiness Probe), and Resume Failed."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.collectors.stockbit_client import (
    get_previous_trading_days,
    stockbit_client,
)
from app.config import settings
from app.database import AsyncSessionLocal
from app.models import (
    BrokerSummaryDaily,
    BrokerSummaryMeta,
    JobRun,
    JobTaskLog,
    Ticker,
)
from app.redis_client import get_redis, publish_event

CANCEL_KEY_PREFIX = "stockbit:job:cancel:"


async def request_job_cancel(job_run_id: str) -> None:
    r = get_redis()
    await r.set(f"{CANCEL_KEY_PREFIX}{job_run_id}", "1", ex=3600)


async def _is_job_cancelled(job_run_id: uuid.UUID) -> bool:
    try:
        r = get_redis()
        return bool(await r.exists(f"{CANCEL_KEY_PREFIX}{job_run_id}"))
    except Exception:
        return False


async def check_eod_data_readiness(target_date: date, allow_simulation: bool = False) -> bool:
    """
    Verify whether Stockbit has published closing Broker Summary data for `target_date`.
    Professor note: IDX closes at 17:15 WITA, but Broksum typically appears around 18:00-19:00 WITA.
    """
    probe_tickers = settings.broksum.readiness_probe_tickers or ["BBCA", "BBRI", "BMRI"]
    ready_hits = 0
    for ticker in probe_tickers[:4]:
        try:
            parsed = await stockbit_client.fetch_broksum(
                ticker=ticker,
                trade_date=target_date,
                market_type="RG",
                investor_type="ALL",
                allow_simulation=allow_simulation,
            )
            if not parsed["is_empty"] and len(parsed["brokers"]) >= 2:
                ready_hits += 1
                if ready_hits >= 2:
                    return True
        except Exception:
            continue
    return False


async def _save_broksum_result(
    ticker: str,
    trade_date: date,
    market_type: str,
    investor_type: str,
    parsed: dict[str, Any],
) -> int:
    """Perform atomic PostgreSQL UPSERT for both `broker_summary_meta` and `broker_summary_daily`."""
    if parsed["is_empty"] or not parsed["brokers"]:
        return 0

    now = datetime.now(timezone.utc)
    meta = parsed["meta"]
    brokers = parsed["brokers"]

    async with AsyncSessionLocal() as session:
        meta_stmt = pg_insert(BrokerSummaryMeta).values(
            ticker=ticker,
            trade_date=trade_date,
            market_type=market_type,
            investor_type=investor_type,
            bandar_action=meta["bandar_action"],
            bandar_score=meta["bandar_score"],
            top1_net_val=meta["top1_net_val"],
            top3_net_val=meta["top3_net_val"],
            top5_net_val=meta["top5_net_val"],
            total_buy_lot=meta["total_buy_lot"],
            total_buy_val=meta["total_buy_val"],
            total_sell_lot=meta["total_sell_lot"],
            total_sell_val=meta["total_sell_val"],
            captured_at=now,
        )
        meta_stmt = meta_stmt.on_conflict_do_update(
            constraint="uq_broksum_meta",
            set_={
                "bandar_action": meta_stmt.excluded.bandar_action,
                "bandar_score": meta_stmt.excluded.bandar_score,
                "top1_net_val": meta_stmt.excluded.top1_net_val,
                "top3_net_val": meta_stmt.excluded.top3_net_val,
                "top5_net_val": meta_stmt.excluded.top5_net_val,
                "total_buy_lot": meta_stmt.excluded.total_buy_lot,
                "total_buy_val": meta_stmt.excluded.total_buy_val,
                "total_sell_lot": meta_stmt.excluded.total_sell_lot,
                "total_sell_val": meta_stmt.excluded.total_sell_val,
                "captured_at": now,
            },
        )
        await session.execute(meta_stmt)

        daily_rows = [
            {
                "ticker": ticker,
                "trade_date": trade_date,
                "market_type": market_type,
                "investor_type": investor_type,
                "broker_code": b["broker_code"],
                "buy_lot": b["buy_lot"],
                "buy_val": b["buy_val"],
                "buy_freq": b["buy_freq"],
                "buy_avg": b["buy_avg"],
                "sell_lot": b["sell_lot"],
                "sell_val": b["sell_val"],
                "sell_freq": b["sell_freq"],
                "sell_avg": b["sell_avg"],
                "captured_at": now,
            }
            for b in brokers
        ]

        daily_stmt = pg_insert(BrokerSummaryDaily).values(daily_rows)
        daily_stmt = daily_stmt.on_conflict_do_update(
            constraint="uq_broksum_daily",
            set_={
                "buy_lot": daily_stmt.excluded.buy_lot,
                "buy_val": daily_stmt.excluded.buy_val,
                "buy_freq": daily_stmt.excluded.buy_freq,
                "buy_avg": daily_stmt.excluded.buy_avg,
                "sell_lot": daily_stmt.excluded.sell_lot,
                "sell_val": daily_stmt.excluded.sell_val,
                "sell_freq": daily_stmt.excluded.sell_freq,
                "sell_avg": daily_stmt.excluded.sell_avg,
                "captured_at": now,
            },
        )
        await session.execute(daily_stmt)
        await session.commit()

    return len(daily_rows)


async def _execute_broksum_tasks_parallel(
    run_id: uuid.UUID,
    tasks: list[tuple[str, date]],
    market_type: str,
    investor_types: list[str],
    allow_simulation: bool,
) -> dict[str, Any]:
    """Fan out `(ticker, trade_date)` tasks across `broksum_concurrency` async workers."""
    concurrency = max(1, settings.workers.broksum_concurrency)
    sem = asyncio.Semaphore(concurrency)

    counters = {"success": 0, "empty": 0, "failed": 0, "done": 0}
    total = len(tasks)
    lock = asyncio.Lock()

    async def _worker(ticker: str, t_date: date) -> None:
        if await _is_job_cancelled(run_id):
            return
        async with sem:
            if await _is_job_cancelled(run_id):
                return
            t0 = time.perf_counter()
            status = "SUCCESS"
            rows_total = 0
            err_msg: str | None = None

            try:
                for inv in investor_types:
                    parsed = await stockbit_client.fetch_broksum(
                        ticker=ticker,
                        trade_date=t_date,
                        market_type=market_type,
                        investor_type=inv,
                        allow_simulation=allow_simulation,
                    )
                    saved = await _save_broksum_result(
                        ticker=ticker,
                        trade_date=t_date,
                        market_type=market_type,
                        investor_type=inv,
                        parsed=parsed,
                    )
                    rows_total += saved
                if rows_total == 0:
                    status = "EMPTY_NO_TRADE"
            except Exception as exc:
                status = "FAILED"
                err_msg = str(exc)[:500]

            elapsed_ms = int((time.perf_counter() - t0) * 1000)

            async with AsyncSessionLocal() as session:
                log_stmt = pg_insert(JobTaskLog).values(
                    job_run_id=run_id,
                    ticker=ticker,
                    target_date=t_date,
                    status=status,
                    attempt_count=1,
                    rows_saved=rows_total,
                    duration_ms=elapsed_ms,
                    error_message=err_msg,
                    updated_at=datetime.now(timezone.utc),
                )
                log_stmt = log_stmt.on_conflict_do_update(
                    constraint="uq_job_task_ticker_date",
                    set_={
                        "status": status,
                        "attempt_count": JobTaskLog.attempt_count + 1,
                        "rows_saved": rows_total,
                        "duration_ms": elapsed_ms,
                        "error_message": err_msg,
                        "updated_at": datetime.now(timezone.utc),
                    },
                )
                await session.execute(log_stmt)
                await session.commit()

            async with lock:
                counters["done"] += 1
                if status == "SUCCESS":
                    counters["success"] += 1
                elif status == "EMPTY_NO_TRADE":
                    counters["empty"] += 1
                else:
                    counters["failed"] += 1

                # Periodically flush progress to job_runs & WebSocket every 10 tasks or at end
                if counters["done"] % 10 == 0 or counters["done"] == total:
                    async with AsyncSessionLocal() as s2:
                        await s2.execute(
                            update(JobRun)
                            .where(JobRun.id == run_id)
                            .values(
                                success_tasks=counters["success"],
                                empty_tasks=counters["empty"],
                                failed_tasks=counters["failed"],
                            )
                        )
                        await s2.commit()
                    await publish_event(
                        "JOB_PROGRESS",
                        f"Progres Broksum: {counters['done']}/{total} tugas selesai "
                        f"(Sukses: {counters['success']}, Kosong: {counters['empty']}, Gagal: {counters['failed']})",
                        level="info",
                        payload={
                            "job_run_id": str(run_id),
                            "done": counters["done"],
                            "total": total,
                            **counters,
                        },
                    )

    await asyncio.gather(*(_worker(tk, dt) for tk, dt in tasks))

    cancelled = await _is_job_cancelled(run_id)
    final_status = (
        "CANCELLED"
        if cancelled
        else (
            "COMPLETED"
            if counters["failed"] == 0
            else ("PARTIAL" if counters["success"] + counters["empty"] > 0 else "FAILED")
        )
    )

    async with AsyncSessionLocal() as session:
        await session.execute(
            update(JobRun)
            .where(JobRun.id == run_id)
            .values(
                status=final_status,
                success_tasks=counters["success"],
                empty_tasks=counters["empty"],
                failed_tasks=counters["failed"],
                finished_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()

    await publish_event(
        "JOB_FINISHED",
        f"Job Broksum ({run_id}) selesai dengan status {final_status}.",
        level="success" if final_status == "COMPLETED" else "warning",
        payload={"job_run_id": str(run_id), "status": final_status, **counters},
    )
    return {"job_run_id": str(run_id), "status": final_status, **counters}


async def _load_target_tickers(explicit_tickers: list[str] | None = None) -> list[str]:
    async with AsyncSessionLocal() as session:
        if explicit_tickers:
            cleaned = [t.strip().upper() for t in explicit_tickers if t.strip()]
            # Ensure tickers exist in master table so FK never fails
            if cleaned:
                stmt = pg_insert(Ticker).values(
                    [{"ticker": c, "company_name": c, "is_active": True} for c in cleaned]
                ).on_conflict_do_nothing(index_elements=[Ticker.ticker])
                await session.execute(stmt)
                await session.commit()
            return cleaned
        res = await session.scalars(
            select(Ticker.ticker).where(Ticker.is_active.is_(True)).order_by(Ticker.ticker.asc())
        )
        return list(res.all())


async def run_historical_broksum_job(
    days: int | None = None,
    tickers: list[str] | None = None,
    market_type: str = "RG",
    investor_type: str = "ALL",
    triggered_by: str = "MANUAL_UI",
    allow_simulation: bool = False,
) -> dict[str, Any]:
    """Job 1: Capture historical `x` trading days (daily grain) across all active IDX tickers."""
    x_days = days or settings.broksum.default_historical_days
    wita_today = datetime.now(ZoneInfo(settings.timezone)).date()
    trading_days = get_previous_trading_days(x_days, anchor=wita_today)
    target_tickers = await _load_target_tickers(tickers)
    inv_types = [investor_type] if investor_type != "MULTI" else settings.broksum.investor_types

    tasks = [(tk, dt) for dt in trading_days for tk in target_tickers]
    run_id = uuid.uuid4()

    async with AsyncSessionLocal() as session:
        job = JobRun(
            id=run_id,
            job_type="BROKSUM_HISTORICAL",
            status="RUNNING",
            triggered_by=triggered_by,
            parameters={
                "days": x_days,
                "date_from": trading_days[0].isoformat() if trading_days else None,
                "date_to": trading_days[-1].isoformat() if trading_days else None,
                "ticker_count": len(target_tickers),
                "market_type": market_type,
                "investor_types": inv_types,
                "simulation_fallback": allow_simulation,
            },
            total_tasks=len(tasks),
        )
        session.add(job)
        await session.commit()

    await publish_event(
        "JOB_STARTED",
        f"Job 1 (Historis {x_days} Hari Bursa) dimulai untuk {len(target_tickers)} ticker ({len(tasks)} tugas).",
        level="info",
        payload={"job_run_id": str(run_id), "total_tasks": len(tasks)},
    )

    return await _execute_broksum_tasks_parallel(
        run_id=run_id,
        tasks=tasks,
        market_type=market_type,
        investor_types=inv_types,
        allow_simulation=allow_simulation,
    )


async def run_eod_broksum_job(
    target_date: date | None = None,
    skip_readiness_probe: bool = False,
    triggered_by: str = "SCHEDULER_WITA",
    allow_simulation: bool = False,
) -> dict[str, Any]:
    """Job 2: Capture today's market-closing Broker Summary across all active IDX tickers."""
    t_date = target_date or datetime.now(ZoneInfo(settings.timezone)).date()

    if not skip_readiness_probe:
        is_ready = await check_eod_data_readiness(t_date, allow_simulation=allow_simulation)
        if not is_ready:
            await publish_event(
                "EOD_NOT_READY",
                f"Data penutupan Broksum tanggal {t_date.isoformat()} belum rilis di Stockbit; akan dicek ulang otomatis.",
                level="warning",
                payload={"target_date": t_date.isoformat()},
            )
            return {
                "status": "DATA_NOT_READY",
                "target_date": t_date.isoformat(),
                "message": "Data penutupan belum tersedia di Stockbit.",
            }

    target_tickers = await _load_target_tickers(None)
    tasks = [(tk, t_date) for tk in target_tickers]
    inv_types = settings.broksum.investor_types
    run_id = uuid.uuid4()

    async with AsyncSessionLocal() as session:
        job = JobRun(
            id=run_id,
            job_type="BROKSUM_EOD",
            status="RUNNING",
            triggered_by=triggered_by,
            parameters={
                "target_date": t_date.isoformat(),
                "ticker_count": len(target_tickers),
                "investor_types": inv_types,
                "simulation_fallback": allow_simulation,
            },
            total_tasks=len(tasks),
        )
        session.add(job)
        await session.commit()

    await publish_event(
        "JOB_STARTED",
        f"Job 2 (EOD Penutupan {t_date.isoformat()}) dimulai untuk seluruh {len(target_tickers)} ticker BEI.",
        level="info",
        payload={"job_run_id": str(run_id), "total_tasks": len(tasks)},
    )

    return await _execute_broksum_tasks_parallel(
        run_id=run_id,
        tasks=tasks,
        market_type="RG",
        investor_types=inv_types,
        allow_simulation=allow_simulation,
    )


async def resume_failed_broksum_tasks(
    job_run_id: uuid.UUID,
    allow_simulation: bool = False,
) -> dict[str, Any]:
    """Re-execute only FAILED tasks from a previous JobRun without repeating succeeded tickers."""
    async with AsyncSessionLocal() as session:
        job = await session.get(JobRun, job_run_id)
        if not job:
            raise ValueError(f"JobRun {job_run_id} tidak ditemukan.")
        res = await session.execute(
            select(JobTaskLog.ticker, JobTaskLog.target_date).where(
                JobTaskLog.job_run_id == job_run_id,
                JobTaskLog.status == "FAILED",
            )
        )
        failed_rows = [(r[0], r[1]) for r in res.all() if r[1] is not None]
        if not failed_rows:
            return {"job_run_id": str(job_run_id), "status": job.status, "message": "Tidak ada task gagal."}

        job.status = "RUNNING"
        inv_types = job.parameters.get("investor_types") or ["ALL"]
        market_type = job.parameters.get("market_type") or "RG"
        await session.commit()

    await publish_event(
        "JOB_RESUMED",
        f"Melanjutkan ulang {len(failed_rows)} task gagal pada Job {job_run_id}...",
        level="info",
    )
    res_summary = await _execute_broksum_tasks_parallel(
        run_id=job_run_id,
        tasks=failed_rows,
        market_type=market_type,
        investor_types=inv_types,
        allow_simulation=allow_simulation,
    )
    # Recompute exact totals from job_task_logs
    async with AsyncSessionLocal() as session:
        logs = (
            await session.execute(
                select(JobTaskLog.status).where(JobTaskLog.job_run_id == job_run_id)
            )
        ).scalars().all()
        succ = sum(1 for s in logs if s == "SUCCESS")
        emp = sum(1 for s in logs if s == "EMPTY_NO_TRADE")
        fail = sum(1 for s in logs if s == "FAILED")
        final_st = "COMPLETED" if fail == 0 else "PARTIAL"
        await session.execute(
            update(JobRun)
            .where(JobRun.id == job_run_id)
            .values(
                status=final_st,
                success_tasks=succ,
                empty_tasks=emp,
                failed_tasks=fail,
                finished_at=datetime.now(timezone.utc),
            )
        )
        await session.commit()
    res_summary["status"] = final_st
    return res_summary
