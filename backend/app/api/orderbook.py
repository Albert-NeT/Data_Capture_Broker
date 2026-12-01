"""Orderbook Capture API, Watchlist Management, Live Snapshot, CSV Export, and Safe Per-Ticker Truncate."""

from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.collectors.orderbook_collector import (
    export_orderbook_flattened_rows,
    get_latest_orderbook_snapshot,
    orderbook_engine,
    truncate_all_orderbook_tables,
    truncate_orderbook_ticker,
)
from app.config import save_config_yaml, settings
from app.database import get_db, list_orderbook_tables, sanitize_ticker
from app.models import Ticker
from app.schemas import OrderbookControlRequest, WatchlistToggleRequest

router = APIRouter(prefix="/api/orderbook", tags=["Orderbook"])


@router.get("/status")
async def get_orderbook_status(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    tables = await list_orderbook_tables(session)
    return {
        "engine": orderbook_engine.get_runtime_stats(),
        "tables": tables,
    }


@router.post("/control")
async def control_orderbook_engine(req: OrderbookControlRequest) -> dict[str, Any]:
    if req.max_levels is not None:
        settings.orderbook.max_levels = req.max_levels
        save_config_yaml(settings)

    if req.action == "start":
        state = await orderbook_engine.start(
            tickers=req.tickers,
            max_levels=req.max_levels,
            allow_simulation=req.use_simulation_if_no_jwt,
        )
        return {"ok": True, "action": "start", "engine": state}

    if req.action == "stop":
        state = await orderbook_engine.stop()
        return {"ok": True, "action": "stop", "engine": state}

    if req.action == "capture_once":
        summary = await orderbook_engine.capture_batch_once(
            tickers=req.tickers,
            max_levels=req.max_levels,
            allow_simulation=req.use_simulation_if_no_jwt,
        )
        return {"ok": True, "action": "capture_once", "summary": summary}

    raise HTTPException(status_code=400, detail=f"Action tidak dikenal: {req.action}")


@router.post("/watchlist")
async def update_orderbook_watchlist(
    req: WatchlistToggleRequest,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cleaned = [sanitize_ticker(t) for t in req.tickers if t.strip()]
    if not cleaned:
        raise HTTPException(status_code=400, detail="Daftar ticker kosong.")
    await session.execute(
        update(Ticker)
        .where(Ticker.ticker.in_(cleaned))
        .values(track_orderbook=req.track_orderbook)
    )
    await session.commit()
    return {"ok": True, "updated": len(cleaned), "track_orderbook": req.track_orderbook}


@router.post("/watchlist/preset")
async def apply_watchlist_preset(
    preset: str = Query(..., pattern="^(lq45|all|clear)$"),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if preset == "clear":
        await session.execute(update(Ticker).values(track_orderbook=False))
        settings.orderbook.scope = "watchlist"
    elif preset == "lq45":
        await session.execute(update(Ticker).values(track_orderbook=False))
        await session.execute(
            update(Ticker).where(Ticker.is_lq45.is_(True)).values(track_orderbook=True)
        )
        settings.orderbook.scope = "watchlist"
    elif preset == "all":
        await session.execute(
            update(Ticker).where(Ticker.is_active.is_(True)).values(track_orderbook=True)
        )
        settings.orderbook.scope = "all_active"
    await session.commit()
    save_config_yaml(settings)
    return {"ok": True, "preset": preset, "scope": settings.orderbook.scope}


@router.get("/snapshot/{ticker}")
async def read_latest_snapshot(
    ticker: str,
    fetch_if_empty: bool = Query(default=False),
    allow_simulation: bool = Query(default=False),
) -> dict[str, Any]:
    tk = sanitize_ticker(ticker)
    snap = await get_latest_orderbook_snapshot(tk)
    if snap is None and fetch_if_empty:
        await orderbook_engine.capture_single_ticker(
            tk,
            max_levels=settings.orderbook.max_levels,
            allow_simulation=allow_simulation,
        )
        snap = await get_latest_orderbook_snapshot(tk)
    return {"ticker": tk, "snapshot": snap}


@router.get("/export/{ticker}.csv")
async def export_ticker_orderbook_csv(
    ticker: str,
    limit: int = Query(default=500, ge=1, le=10000),
) -> StreamingResponse:
    tk = sanitize_ticker(ticker)
    rows = await export_orderbook_flattened_rows(tk, limit=limit)
    buf = io.StringIO()
    fieldnames = [
        "ticker",
        "captured_at",
        "open",
        "high",
        "low",
        "prev",
        "last",
        "ara",
        "arb",
        "total_lot",
        "total_val",
        "avg_price",
        "level",
        "bid_freq",
        "bid_lot",
        "bid_price",
        "ask_price",
        "ask_lot",
        "ask_freq",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="orderbook_{tk}.csv"'},
    )


@router.post("/truncate/{ticker}")
async def api_truncate_ticker_table(ticker: str) -> dict[str, Any]:
    res = await truncate_orderbook_ticker(ticker)
    return {"ok": True, **res}


@router.post("/truncate-all")
async def api_truncate_all_tables() -> dict[str, Any]:
    res = await truncate_all_orderbook_tables()
    return {"ok": True, **res}
