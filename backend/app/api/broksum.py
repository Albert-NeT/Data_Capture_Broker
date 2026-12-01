"""Broker Summary Explorer (Single-Day & Dynamic x-Day SQL Aggregation), Export CSV, and Staging Truncate."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db, sanitize_ticker
from app.models import Ticker
from app.redis_client import publish_event

router = APIRouter(prefix="/api/broksum", tags=["Broker Summary"])


@router.get("/tickers")
async def get_available_tickers(
    q: str = Query(default="", description="Filter kode saham atau nama perusahaan"),
    only_watchlist: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=1200),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(Ticker).where(Ticker.is_active.is_(True))
    if only_watchlist:
        stmt = stmt.where(Ticker.track_orderbook.is_(True))
    if q.strip():
        term = f"%{q.strip().upper()}%"
        stmt = stmt.where((Ticker.ticker.ilike(term)) | (Ticker.company_name.ilike(term)))
    stmt = stmt.order_by(Ticker.is_lq45.desc(), Ticker.ticker.asc()).limit(limit)
    rows = (await session.scalars(stmt)).all()
    return [
        {
            "ticker": r.ticker,
            "company_name": r.company_name,
            "sector": r.sector,
            "board": r.board,
            "is_lq45": r.is_lq45,
            "track_orderbook": r.track_orderbook,
        }
        for r in rows
    ]


@router.get("/captured-overview")
async def get_captured_tickers_overview(
    q: str = Query(default="", description="Cari kode saham, nama perusahaan, atau sektor"),
    action_filter: str = Query(default="", description="Filter Big Acc, Acc, Neutral, Dist, Big Dist"),
    investor_type: str = Query(default="ALL"),
    limit: int = Query(default=100, ge=1, le=1000),
    session: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """
    Return a browsable list of tickers (prioritizing those that already have captured Broksum data,
    plus active master tickers) so users never need to memorize stock codes!
    """
    clauses = ["t.is_active = TRUE"]
    params: dict[str, Any] = {"inv": investor_type, "lim": limit}

    if q.strip():
        params["q"] = f"%{q.strip()}%"
        clauses.append(
            "(t.ticker ILIKE :q OR t.company_name ILIKE :q OR t.sector ILIKE :q)"
        )
    if action_filter.strip():
        params["act"] = action_filter.strip()
        clauses.append("latest.bandar_action = :act")

    where_sql = " AND ".join(clauses)
    sql = text(
        f"""
        SELECT
            t.ticker,
            t.company_name,
            t.sector,
            t.is_lq45,
            latest.trade_date::text AS latest_date,
            COALESCE(latest.bandar_action, 'Belum Ditarik') AS bandar_action,
            COALESCE(latest.bandar_score, 0)::float AS bandar_score,
            COALESCE(latest.top3_net_val, 0)::float AS top3_net_val,
            COALESCE(latest.total_buy_val, 0)::float AS total_buy_val
        FROM public.tickers t
        LEFT JOIN LATERAL (
            SELECT m.trade_date, m.bandar_action, m.bandar_score, m.top3_net_val, m.total_buy_val
            FROM public.broker_summary_meta m
            WHERE m.ticker = t.ticker
              AND m.investor_type = :inv
            ORDER BY m.trade_date DESC
            LIMIT 1
        ) latest ON TRUE
        WHERE {where_sql}
        ORDER BY
            (latest.trade_date IS NOT NULL) DESC,
            latest.trade_date DESC NULLS LAST,
            ABS(COALESCE(latest.top3_net_val, 0)) DESC,
            t.is_lq45 DESC,
            t.ticker ASC
        LIMIT :lim
        """
    )
    rows = (await session.execute(sql, params)).mappings().all()
    return [dict(r) for r in rows]


@router.get("/dates")
async def get_captured_dates(
    ticker: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> list[str]:
    if ticker:
        sql = text(
            "SELECT DISTINCT trade_date::text AS dt FROM public.broker_summary_daily "
            "WHERE ticker = :tk ORDER BY dt DESC LIMIT 120"
        )
        rows = (await session.execute(sql, {"tk": sanitize_ticker(ticker)})).scalars().all()
    else:
        sql = text(
            "SELECT DISTINCT trade_date::text AS dt FROM public.broker_summary_daily "
            "ORDER BY dt DESC LIMIT 120"
        )
        rows = (await session.execute(sql)).scalars().all()
    return list(rows)


@router.get("/summary")
async def query_broker_summary(
    ticker: str = Query(..., description="Kode saham BEI, misal BBCA"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    market_type: str = Query(default="RG"),
    investor_type: str = Query(default="ALL"),
    mode: str = Query(default="net", pattern="^(net|gross)$"),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """
    Query Broker Summary directly from daily-grain PostgreSQL storage.
    Automatically aggregates across any `x` trading days (`date_from`..`date_to`) via SQL!
    """
    tk = sanitize_ticker(ticker)

    # Resolve latest captured date for this ticker if not specified
    if not date_to:
        latest_dt = await session.scalar(
            text(
                "SELECT MAX(trade_date) FROM public.broker_summary_daily "
                "WHERE ticker = :tk AND market_type = :mkt AND investor_type = :inv"
            ),
            {"tk": tk, "mkt": market_type, "inv": investor_type},
        )
        date_to = latest_dt or date.today()
    if not date_from:
        date_from = date_to

    agg_sql = text(
        """
        SELECT
            d.broker_code,
            COALESCE(bc.broker_name, d.broker_code) AS broker_name,
            COALESCE(bc.category, 'Local') AS broker_category,
            SUM(d.buy_lot)::bigint AS buy_lot,
            SUM(d.buy_val)::numeric(20,2) AS buy_val,
            SUM(d.buy_freq)::int AS buy_freq,
            CASE WHEN SUM(d.buy_lot) > 0
                 THEN ROUND(SUM(d.buy_val) / (SUM(d.buy_lot) * 100.0), 0)
                 ELSE 0 END AS buy_avg,
            SUM(d.sell_lot)::bigint AS sell_lot,
            SUM(d.sell_val)::numeric(20,2) AS sell_val,
            SUM(d.sell_freq)::int AS sell_freq,
            CASE WHEN SUM(d.sell_lot) > 0
                 THEN ROUND(SUM(d.sell_val) / (SUM(d.sell_lot) * 100.0), 0)
                 ELSE 0 END AS sell_avg,
            SUM(d.net_lot)::bigint AS net_lot,
            SUM(d.net_val)::numeric(20,2) AS net_val,
            COUNT(DISTINCT d.trade_date)::int AS days_counted
        FROM public.broker_summary_daily d
        LEFT JOIN public.broker_codes bc ON bc.broker_code = d.broker_code
        WHERE d.ticker = :tk
          AND d.trade_date BETWEEN :d_from AND :d_to
          AND d.market_type = :mkt
          AND d.investor_type = :inv
        GROUP BY d.broker_code, bc.broker_name, bc.category
        """
    )

    res = await session.execute(
        agg_sql,
        {
            "tk": tk,
            "d_from": date_from,
            "d_to": date_to,
            "mkt": market_type,
            "inv": investor_type,
        },
    )
    raw_rows = [dict(r) for r in res.mappings().all()]

    buyers: list[dict[str, Any]] = []
    sellers: list[dict[str, Any]] = []

    for r in raw_rows:
        item = {
            "broker_code": r["broker_code"],
            "broker_name": r["broker_name"],
            "category": r["broker_category"],
            "buy_lot": int(r["buy_lot"] or 0),
            "buy_val": float(r["buy_val"] or 0),
            "buy_freq": int(r["buy_freq"] or 0),
            "buy_avg": float(r["buy_avg"] or 0),
            "sell_lot": int(r["sell_lot"] or 0),
            "sell_val": float(r["sell_val"] or 0),
            "sell_freq": int(r["sell_freq"] or 0),
            "sell_avg": float(r["sell_avg"] or 0),
            "net_lot": int(r["net_lot"] or 0),
            "net_val": float(r["net_val"] or 0),
        }
        if mode == "net":
            if item["net_val"] > 0:
                buyers.append(
                    {
                        "broker_code": item["broker_code"],
                        "broker_name": item["broker_name"],
                        "category": item["category"],
                        "val": item["net_val"],
                        "lot": item["net_lot"],
                        "freq": item["buy_freq"],
                        "avg": item["buy_avg"],
                    }
                )
            elif item["net_val"] < 0:
                sellers.append(
                    {
                        "broker_code": item["broker_code"],
                        "broker_name": item["broker_name"],
                        "category": item["category"],
                        "val": abs(item["net_val"]),
                        "lot": abs(item["net_lot"]),
                        "freq": item["sell_freq"],
                        "avg": item["sell_avg"],
                    }
                )
        else:
            if item["buy_val"] > 0:
                buyers.append(
                    {
                        "broker_code": item["broker_code"],
                        "broker_name": item["broker_name"],
                        "category": item["category"],
                        "val": item["buy_val"],
                        "lot": item["buy_lot"],
                        "freq": item["buy_freq"],
                        "avg": item["buy_avg"],
                    }
                )
            if item["sell_val"] > 0:
                sellers.append(
                    {
                        "broker_code": item["broker_code"],
                        "broker_name": item["broker_name"],
                        "category": item["category"],
                        "val": item["sell_val"],
                        "lot": item["sell_lot"],
                        "freq": item["sell_freq"],
                        "avg": item["sell_avg"],
                    }
                )

    buyers.sort(key=lambda x: x["val"], reverse=True)
    sellers.sort(key=lambda x: x["val"], reverse=True)

    total_buy_val = sum(b["val"] for b in buyers) or 1.0
    top3_buy = sum(b["val"] for b in buyers[:3])
    top3_sell = sum(s["val"] for s in sellers[:3])
    net_top3 = top3_buy - top3_sell
    ratio = (net_top3 / total_buy_val) * 100.0 if raw_rows else 0.0
    score = max(-100.0, min(100.0, round(ratio * 1.8, 1)))

    if not raw_rows:
        bandar_action = "No Data"
    elif score >= 35:
        bandar_action = "Big Acc"
    elif score >= 10:
        bandar_action = "Acc"
    elif score <= -35:
        bandar_action = "Big Dist"
    elif score <= -10:
        bandar_action = "Dist"
    else:
        bandar_action = "Neutral"

    days_covered = max((r["days_counted"] for r in raw_rows), default=0)

    return {
        "ticker": tk,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "days_covered": days_covered,
        "market_type": market_type,
        "investor_type": investor_type,
        "mode": mode,
        "bandar_action": bandar_action,
        "bandar_score": score,
        "top3_net_val": net_top3,
        "buyers": buyers[:25],
        "sellers": sellers[:25],
    }


@router.get("/export.csv")
async def export_broksum_csv(
    ticker: str | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    clauses = ["1=1"]
    params: dict[str, Any] = {}
    if ticker:
        clauses.append("ticker = :tk")
        params["tk"] = sanitize_ticker(ticker)
    if date_from:
        clauses.append("trade_date >= :d1")
        params["d1"] = date_from
    if date_to:
        clauses.append("trade_date <= :d2")
        params["d2"] = date_to

    where_str = " AND ".join(clauses)
    sql = text(
        f"""
        SELECT ticker, trade_date::text, market_type, investor_type, broker_code,
               buy_lot, buy_val, buy_freq, buy_avg,
               sell_lot, sell_val, sell_freq, sell_avg,
               net_lot, net_val, captured_at::text
        FROM public.broker_summary_daily
        WHERE {where_str}
        ORDER BY trade_date DESC, ticker ASC, net_val DESC
        LIMIT 50000
        """
    )
    rows = (await session.execute(sql, params)).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ticker",
            "trade_date",
            "market_type",
            "investor_type",
            "broker_code",
            "buy_lot",
            "buy_val",
            "buy_freq",
            "buy_avg",
            "sell_lot",
            "sell_val",
            "sell_freq",
            "sell_avg",
            "net_lot",
            "net_val",
            "captured_at",
        ]
    )
    for r in rows:
        writer.writerow(list(r))
    buf.seek(0)
    filename = f"broksum_{ticker or 'ALL'}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/truncate")
async def truncate_broksum_staging(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Optional safeguard when professor requests staging cleanup after data consumption."""
    await session.execute(
        text("TRUNCATE TABLE public.broker_summary_daily, public.broker_summary_meta RESTART IDENTITY")
    )
    await session.commit()
    await publish_event(
        "BROKSUM_TRUNCATED",
        "Tabel staging Broker Summary telah dikosongkan (TRUNCATE).",
        level="warning",
    )
    return {"ok": True, "message": "Seluruh tabel Broker Summary berhasil di-truncate."}
