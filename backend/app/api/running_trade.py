"""Running Trade (Time & Sales) API, Watchlist Management, HAKA/HAKI Analytics, CSV Export, and Partition Truncate."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.collectors.running_trade_collector import (
    export_running_trades_rows,
    get_recent_running_trades,
    get_running_trade_analytics,
    running_trade_engine,
    truncate_running_trades,
)
from app.config import save_config_yaml, settings
from app.database import get_db, list_running_trade_partitions, sanitize_ticker
from app.models import Ticker
from app.redis_client import publish_engine_command
from app.schemas import (
    RunningTradeControlRequest,
    RunningTradeTruncateRequest,
    RunningTradeWatchlistRequest,
)

router = APIRouter(prefix="/api/running-trade", tags=["Running Trade"])


@router.get("/status")
async def get_running_trade_status(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    partitions = await list_running_trade_partitions(session)
    watchlist = (
        await session.scalars(
            select(Ticker.ticker)
            .where(Ticker.is_active.is_(True), Ticker.track_running_trade.is_(True))
            .order_by(Ticker.ticker.asc())
        )
    ).all()
    return {
        "engine": running_trade_engine.get_runtime_stats(),
        "partitions": partitions,
        "watchlist": list(watchlist),
    }


@router.post("/control")
async def control_running_trade_engine(req: RunningTradeControlRequest) -> dict[str, Any]:
    changed_cfg = False
    if req.scope is not None and req.scope != settings.running_trade.scope:
        settings.running_trade.scope = req.scope
        changed_cfg = True
    if req.min_lot is not None and req.min_lot != settings.running_trade.min_lot:
        settings.running_trade.min_lot = req.min_lot
        changed_cfg = True
    if changed_cfg:
        save_config_yaml(settings)
        await publish_engine_command({"action": "reload_settings"})

    if req.action == "start":
        state = await running_trade_engine.start(
            tickers=req.tickers,
            scope=req.scope,
            min_lot=req.min_lot,
            allow_simulation=req.use_simulation_if_no_jwt,
        )
        return {"ok": True, "action": "start", "engine": state}

    if req.action == "stop":
        state = await running_trade_engine.stop()
        return {"ok": True, "action": "stop", "engine": state}

    if req.action == "capture_once":
        summary = await running_trade_engine.capture_cycle_once(
            tickers=req.tickers,
            scope=req.scope,
            min_lot=req.min_lot,
            allow_simulation=req.use_simulation_if_no_jwt,
            flush_immediately=True,
        )
        return {"ok": True, "action": "capture_once", "summary": summary}

    raise HTTPException(status_code=400, detail=f"Action tidak dikenal: {req.action}")


@router.post("/watchlist")
async def update_running_trade_watchlist(
    req: RunningTradeWatchlistRequest,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cleaned = [sanitize_ticker(t) for t in req.tickers if t.strip()]
    if not cleaned:
        raise HTTPException(status_code=400, detail="Daftar ticker kosong.")
    await session.execute(
        update(Ticker)
        .where(Ticker.ticker.in_(cleaned))
        .values(track_running_trade=req.track_running_trade)
    )
    await session.commit()
    return {
        "ok": True,
        "updated": len(cleaned),
        "track_running_trade": req.track_running_trade,
    }


@router.post("/watchlist/preset")
async def apply_running_trade_preset(
    preset: str = Query(..., pattern="^(lq45|all|clear)$"),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if preset == "clear":
        await session.execute(update(Ticker).values(track_running_trade=False))
        settings.running_trade.scope = "watchlist"
    elif preset == "lq45":
        await session.execute(update(Ticker).values(track_running_trade=False))
        await session.execute(
            update(Ticker).where(Ticker.is_lq45.is_(True)).values(track_running_trade=True)
        )
        settings.running_trade.scope = "watchlist"
    elif preset == "all":
        settings.running_trade.scope = "all_active"
    await session.commit()
    save_config_yaml(settings)
    await publish_engine_command({"action": "reload_settings"})
    return {"ok": True, "preset": preset, "scope": settings.running_trade.scope}


@router.get("/recent")
async def api_recent_running_trades(
    ticker: str | None = Query(default=None),
    trade_date: date | None = Query(default=None),
    side: str | None = Query(default=None, pattern="^(BUY|SELL|ALL)?$"),
    min_lot: int = Query(default=1, ge=1, le=100000),
    limit: int = Query(default=150, ge=1, le=1000),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    eff_side = None if not side or side == "ALL" else side
    trades = await get_recent_running_trades(
        session=session,
        ticker=ticker,
        trade_date=trade_date,
        side=eff_side,
        min_lot=min_lot,
        limit=limit,
    )
    return {"count": len(trades), "trades": trades}


@router.get("/analytics")
async def api_running_trade_analytics(
    trade_date: date | None = Query(default=None),
    ticker: str | None = Query(default=None),
    min_whale_lot: int = Query(default=500, ge=1, le=100000),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await get_running_trade_analytics(
        session=session,
        trade_date=trade_date,
        ticker=ticker,
        min_whale_lot=min_whale_lot,
    )


@router.get("/export.csv")
async def export_running_trades_csv(
    ticker: str | None = Query(default=None),
    trade_date: date | None = Query(default=None),
    min_lot: int = Query(default=1, ge=1, le=100000),
    limit: int = Query(default=5000, ge=1, le=20000),
    session: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    rows = await export_running_trades_rows(
        session=session,
        ticker=ticker,
        trade_date=trade_date,
        min_lot=min_lot,
        limit=limit,
    )
    buf = io.StringIO()
    fieldnames = [
        "trade_date",
        "executed_at",
        "trade_number",
        "ticker",
        "price",
        "change_pct",
        "lot",
        "trade_val",
        "side",
        "market_type",
        "buyer_broker",
        "seller_broker",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    buf.seek(0)
    tk_part = sanitize_ticker(ticker) if ticker and ticker.strip() else "ALL"
    dt_part = trade_date.isoformat() if trade_date else "latest"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="running_trade_{tk_part}_{dt_part}.csv"'},
    )


@router.post("/truncate")
async def api_truncate_running_trades(
    req: RunningTradeTruncateRequest,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await truncate_running_trades(
        session=session,
        trade_date=req.trade_date,
        ticker=req.ticker,
        all_partitions=req.all_partitions,
    )
    return {"ok": True, **res}
