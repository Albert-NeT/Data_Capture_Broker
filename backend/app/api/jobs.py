"""Jobs Management API: Trigger Job 1 (Historical), Job 2 (EOD), Ticker Sync, Resume Failed, and Inspect Logs."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.collectors.broksum_collector import (
    request_job_cancel,
    resume_failed_broksum_tasks,
    run_eod_broksum_job,
    run_historical_broksum_job,
)
from app.collectors.ticker_sync import sync_master_tickers
from app.database import get_db
from app.models import JobRun, JobTaskLog
from app.schemas import EodJobRequest, HistoricalJobRequest

router = APIRouter(prefix="/api/jobs", tags=["Jobs & Workers"])

# Keep strong references to background asyncio tasks so GC never drops them
_background_tasks: set[asyncio.Task[Any]] = set()


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


@router.get("")
async def list_job_runs(
    limit: int = Query(default=30, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = (
        await session.scalars(select(JobRun).order_by(JobRun.started_at.desc()).limit(limit))
    ).all()
    return [
        {
            "id": str(r.id),
            "job_type": r.job_type,
            "status": r.status,
            "triggered_by": r.triggered_by,
            "parameters": r.parameters,
            "total_tasks": r.total_tasks,
            "success_tasks": r.success_tasks,
            "empty_tasks": r.empty_tasks,
            "failed_tasks": r.failed_tasks,
            "notes": r.notes,
            "started_at": r.started_at.isoformat(),
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        }
        for r in rows
    ]


@router.get("/{job_id}/tasks")
async def list_job_task_logs(
    job_id: uuid.UUID,
    status: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(JobTaskLog).where(JobTaskLog.job_run_id == job_id)
    if status:
        stmt = stmt.where(JobTaskLog.status == status.upper())
    stmt = stmt.order_by(JobTaskLog.updated_at.desc()).limit(limit)
    rows = (await session.scalars(stmt)).all()
    return [
        {
            "id": r.id,
            "ticker": r.ticker,
            "target_date": r.target_date.isoformat() if r.target_date else None,
            "status": r.status,
            "attempt_count": r.attempt_count,
            "rows_saved": r.rows_saved,
            "duration_ms": r.duration_ms,
            "error_message": r.error_message,
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/broksum/historical")
async def trigger_historical_job(req: HistoricalJobRequest) -> dict[str, Any]:
    _spawn(
        run_historical_broksum_job(
            days=req.days,
            tickers=req.tickers,
            market_type=req.market_type,
            investor_type=req.investor_type,
            triggered_by="MANUAL_UI",
            allow_simulation=req.use_simulation_if_no_jwt,
        )
    )
    return {
        "ok": True,
        "message": f"Job 1 (Historis {req.days} hari bursa) telah dijalankan di background worker pool.",
    }


@router.post("/broksum/eod")
async def trigger_eod_job(req: EodJobRequest) -> dict[str, Any]:
    _spawn(
        run_eod_broksum_job(
            target_date=req.target_date,
            skip_readiness_probe=req.skip_readiness_probe,
            triggered_by="MANUAL_UI",
            allow_simulation=req.use_simulation_if_no_jwt,
        )
    )
    return {
        "ok": True,
        "message": "Job 2 (Penutupan Harian EOD Seluruh Ticker) telah dijalankan di background worker pool.",
    }


@router.post("/tickers/sync")
async def trigger_ticker_sync() -> dict[str, Any]:
    res = await sync_master_tickers(triggered_by="MANUAL_UI")
    return {"ok": True, **res}


@router.post("/{job_id}/resume")
async def resume_failed_job(
    job_id: uuid.UUID,
    allow_simulation: bool = Query(default=False),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    job = await session.get(JobRun, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="JobRun tidak ditemukan.")
    _spawn(resume_failed_broksum_tasks(job_id, allow_simulation=allow_simulation))
    return {"ok": True, "message": f"Proses resume task gagal untuk Job {job_id} dimulai."}


@router.post("/{job_id}/cancel")
async def cancel_running_job(job_id: uuid.UUID) -> dict[str, Any]:
    await request_job_cancel(str(job_id))
    return {"ok": True, "message": f"Sinyal pembatalan dikirim untuk Job {job_id}."}
