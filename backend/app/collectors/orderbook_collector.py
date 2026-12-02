"""
Dynamic Orderbook Collector & Per-Ticker Table Lifecycle Manager.

Key features:
1. Configurable row depth (`max_levels`, default 5 rows, range 1-12).
2. Isolated per-ticker tables (`orderbook.ob_<ticker>`) so downstream TRUNCATE never collides
   with concurrent worker inserts on other tickers.
3. Redis per-ticker pause lock (`<80ms` drain) before `TRUNCATE TABLE orderbook.ob_<ticker>`.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, text

from app.collectors.stockbit_client import stockbit_client
from app.config import settings
from app.database import (
    AsyncSessionLocal,
    ensure_orderbook_table,
    list_orderbook_tables,
    orderbook_qualified_table,
    sanitize_ticker,
)
from app.models import Ticker
from app.redis_client import (
    ORDERBOOK_ACTIVE_KEY,
    ORDERBOOK_STATS_KEY,
    acquire_ticker_truncate_lock,
    get_redis,
    is_ticker_paused,
    publish_event,
    release_ticker_truncate_lock,
)


class OrderbookEngine:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._running: bool = False
        self._allow_simulation: bool = False
        self._last_hashes: dict[str, str] = {}
        self._stats = {
            "cycles": 0,
            "rows_inserted": 0,
            "dedup_skipped": 0,
            "errors": 0,
            "started_at": None,
        }

    @property
    def is_running(self) -> bool:
        return self._running and self._task is not None and not self._task.done()

    def get_runtime_stats(self) -> dict[str, Any]:
        return {
            "is_running": self.is_running,
            "max_levels": settings.orderbook.max_levels,
            "poll_interval_sec": settings.orderbook.poll_interval_sec,
            "deduplicate_unchanged": settings.orderbook.deduplicate_unchanged,
            "scope": settings.orderbook.scope,
            "simulation_fallback": self._allow_simulation,
            **self._stats,
        }

    async def _mirror_stats(self) -> None:
        try:
            r = get_redis()
            if self.is_running:
                await r.set(ORDERBOOK_ACTIVE_KEY, "1", ex=30)
            else:
                await r.delete(ORDERBOOK_ACTIVE_KEY)
            await r.set(ORDERBOOK_STATS_KEY, json.dumps(self.get_runtime_stats()), ex=60)
        except Exception:
            pass

    async def get_target_tickers(self, explicit: list[str] | None = None) -> list[str]:
        if explicit:
            return [sanitize_ticker(t) for t in explicit if t.strip()]
        async with AsyncSessionLocal() as session:
            stmt = select(Ticker.ticker).where(Ticker.is_active.is_(True))
            if settings.orderbook.scope == "watchlist":
                stmt = stmt.where(Ticker.track_orderbook.is_(True))
            stmt = stmt.order_by(Ticker.ticker.asc())
            rows = (await session.scalars(stmt)).all()
            return [sanitize_ticker(r) for r in rows]

    async def capture_single_ticker(
        self,
        ticker: str,
        max_levels: int | None = None,
        allow_simulation: bool = False,
    ) -> dict[str, Any]:
        safe_ticker = sanitize_ticker(ticker)
        if await is_ticker_paused(safe_ticker):
            return {"ticker": safe_ticker, "status": "PAUSED_FOR_TRUNCATE"}

        depth = max_levels or settings.orderbook.max_levels
        snap = await stockbit_client.fetch_orderbook(
            ticker=safe_ticker,
            max_levels=depth,
            allow_simulation=allow_simulation,
        )

        if settings.orderbook.deduplicate_unchanged:
            prev_hash = self._last_hashes.get(safe_ticker)
            if prev_hash == snap["snapshot_hash"]:
                self._stats["dedup_skipped"] += 1
                return {"ticker": safe_ticker, "status": "DEDUP_SKIPPED", "snapshot": snap}

        async with AsyncSessionLocal() as session:
            qtable = await ensure_orderbook_table(session, safe_ticker)
            if await is_ticker_paused(safe_ticker):
                return {"ticker": safe_ticker, "status": "PAUSED_FOR_TRUNCATE"}

            insert_sql = text(
                f"""
                INSERT INTO {qtable} (
                    captured_at, snapshot_hash, open_price, high_price, low_price,
                    prev_price, last_price, ara_price, arb_price, total_lot, total_val,
                    avg_price, total_bid_lot, total_bid_freq, total_ask_lot, total_ask_freq,
                    depth_captured, levels
                ) VALUES (
                    :captured_at, :snapshot_hash, :open_price, :high_price, :low_price,
                    :prev_price, :last_price, :ara_price, :arb_price, :total_lot, :total_val,
                    :avg_price, :total_bid_lot, :total_bid_freq, :total_ask_lot, :total_ask_freq,
                    :depth_captured, CAST(:levels AS jsonb)
                )
                """
            )
            now = datetime.now(timezone.utc)
            await session.execute(
                insert_sql,
                {
                    "captured_at": now,
                    "snapshot_hash": snap["snapshot_hash"],
                    "open_price": snap["open_price"],
                    "high_price": snap["high_price"],
                    "low_price": snap["low_price"],
                    "prev_price": snap["prev_price"],
                    "last_price": snap["last_price"],
                    "ara_price": snap["ara_price"],
                    "arb_price": snap["arb_price"],
                    "total_lot": snap["total_lot"],
                    "total_val": snap["total_val"],
                    "avg_price": snap["avg_price"],
                    "total_bid_lot": snap["total_bid_lot"],
                    "total_bid_freq": snap["total_bid_freq"],
                    "total_ask_lot": snap["total_ask_lot"],
                    "total_ask_freq": snap["total_ask_freq"],
                    "depth_captured": snap["depth_captured"],
                    "levels": json.dumps(snap["levels"]),
                },
            )
            await session.commit()

        self._last_hashes[safe_ticker] = snap["snapshot_hash"]
        self._stats["rows_inserted"] += 1
        return {
            "ticker": safe_ticker,
            "status": "INSERTED",
            "table": qtable,
            "depth_captured": snap["depth_captured"],
            "snapshot": snap,
        }

    async def capture_batch_once(
        self,
        tickers: list[str] | None = None,
        max_levels: int | None = None,
        allow_simulation: bool = False,
    ) -> dict[str, Any]:
        targets = await self.get_target_tickers(tickers)
        sem = asyncio.Semaphore(max(1, settings.workers.orderbook_concurrency))
        inserted = 0
        skipped = 0
        errors = 0

        async def _one(tk: str) -> None:
            nonlocal inserted, skipped, errors
            async with sem:
                try:
                    res = await self.capture_single_ticker(
                        tk, max_levels=max_levels, allow_simulation=allow_simulation
                    )
                    if res["status"] == "INSERTED":
                        inserted += 1
                    else:
                        skipped += 1
                except Exception:
                    errors += 1
                    self._stats["errors"] += 1

        await asyncio.gather(*(_one(t) for t in targets))
        self._stats["cycles"] += 1
        await self._mirror_stats()
        return {
            "tickers_polled": len(targets),
            "inserted": inserted,
            "skipped": skipped,
            "errors": errors,
            "max_levels": max_levels or settings.orderbook.max_levels,
        }

    async def _loop(self, explicit_tickers: list[str] | None = None) -> None:
        r = get_redis()
        await r.set(ORDERBOOK_ACTIVE_KEY, "1")
        try:
            while self._running:
                await self.capture_batch_once(
                    tickers=explicit_tickers,
                    max_levels=settings.orderbook.max_levels,
                    allow_simulation=self._allow_simulation,
                )
                await asyncio.sleep(max(0.5, settings.orderbook.poll_interval_sec))
        finally:
            await r.delete(ORDERBOOK_ACTIVE_KEY)

    async def start(
        self,
        tickers: list[str] | None = None,
        max_levels: int | None = None,
        allow_simulation: bool = False,
    ) -> dict[str, Any]:
        if max_levels is not None:
            settings.orderbook.max_levels = max(1, min(12, max_levels))
        self._allow_simulation = allow_simulation
        if self.is_running:
            return self.get_runtime_stats()

        self._running = True
        self._stats["started_at"] = datetime.now(timezone.utc).isoformat()
        self._task = asyncio.create_task(self._loop(tickers))
        await self._mirror_stats()
        await publish_event(
            "ORDERBOOK_STARTED",
            f"Perekaman Orderbook aktif (Depth: {settings.orderbook.max_levels} baris, Interval: {settings.orderbook.poll_interval_sec}s).",
            level="success",
        )
        return self.get_runtime_stats()

    async def stop(self) -> dict[str, Any]:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        await self._mirror_stats()
        await publish_event("ORDERBOOK_STOPPED", "Perekaman Orderbook dihentikan.", level="info")
        return self.get_runtime_stats()


orderbook_engine = OrderbookEngine()


async def truncate_orderbook_ticker(ticker: str) -> dict[str, Any]:
    """
    Safely TRUNCATE `orderbook.ob_<ticker>` without colliding with ongoing inserts on this
    or any other ticker table.
    """
    safe_ticker = sanitize_ticker(ticker)
    qtable = orderbook_qualified_table(safe_ticker)

    await acquire_ticker_truncate_lock(safe_ticker)
    try:
        async with AsyncSessionLocal() as session:
            await ensure_orderbook_table(session, safe_ticker)
            await session.execute(text(f"TRUNCATE TABLE {qtable} RESTART IDENTITY"))
            await session.commit()
    finally:
        orderbook_engine._last_hashes.pop(safe_ticker, None)
        await release_ticker_truncate_lock(safe_ticker)

    await publish_event(
        "ORDERBOOK_TRUNCATED",
        f"Tabel {qtable} berhasil dikosongkan (TRUNCATE) secara aman.",
        level="warning",
        payload={"ticker": safe_ticker, "table": qtable},
    )
    return {"ticker": safe_ticker, "table": qtable, "truncated": True}


async def truncate_all_orderbook_tables() -> dict[str, Any]:
    async with AsyncSessionLocal() as session:
        tables = await list_orderbook_tables(session)
    truncated_list: list[str] = []
    for item in tables:
        res = await truncate_orderbook_ticker(item["ticker"])
        truncated_list.append(res["table"])
    return {"count": len(truncated_list), "tables": truncated_list}


async def get_latest_orderbook_snapshot(ticker: str) -> dict[str, Any] | None:
    safe_ticker = sanitize_ticker(ticker)
    qtable = orderbook_qualified_table(safe_ticker)
    async with AsyncSessionLocal() as session:
        await ensure_orderbook_table(session, safe_ticker)
        res = await session.execute(
            text(f"SELECT * FROM {qtable} ORDER BY captured_at DESC LIMIT 1")
        )
        row = res.mappings().first()
        if not row:
            return None
        levels = row["levels"] if isinstance(row["levels"], list) else json.loads(row["levels"])
        return {
            "id": row["id"],
            "ticker": safe_ticker,
            "table": qtable,
            "captured_at": row["captured_at"].isoformat() if row["captured_at"] else None,
            "open_price": row["open_price"],
            "high_price": row["high_price"],
            "low_price": row["low_price"],
            "prev_price": row["prev_price"],
            "last_price": row["last_price"],
            "ara_price": row["ara_price"],
            "arb_price": row["arb_price"],
            "total_lot": row["total_lot"],
            "total_val": float(row["total_val"] or 0),
            "avg_price": float(row["avg_price"] or 0),
            "total_bid_lot": row["total_bid_lot"],
            "total_bid_freq": row["total_bid_freq"],
            "total_ask_lot": row["total_ask_lot"],
            "total_ask_freq": row["total_ask_freq"],
            "depth_captured": row["depth_captured"],
            "levels": levels,
        }


async def export_orderbook_flattened_rows(ticker: str, limit: int = 500) -> list[dict[str, Any]]:
    """Flatten JSONB `levels` into tabular rows per level for CSV export / downstream consumption."""
    safe_ticker = sanitize_ticker(ticker)
    qtable = orderbook_qualified_table(safe_ticker)
    async with AsyncSessionLocal() as session:
        await ensure_orderbook_table(session, safe_ticker)
        res = await session.execute(
            text(f"SELECT * FROM {qtable} ORDER BY captured_at DESC LIMIT :lim"),
            {"lim": max(1, min(10000, limit))},
        )
        snapshots = res.mappings().all()

    flat_rows: list[dict[str, Any]] = []
    for snap in snapshots:
        levels = snap["levels"] if isinstance(snap["levels"], list) else json.loads(snap["levels"])
        ts = snap["captured_at"].isoformat() if snap["captured_at"] else ""
        for lv in levels:
            flat_rows.append(
                {
                    "ticker": safe_ticker,
                    "captured_at": ts,
                    "open": snap["open_price"],
                    "high": snap["high_price"],
                    "low": snap["low_price"],
                    "prev": snap["prev_price"],
                    "last": snap["last_price"],
                    "ara": snap["ara_price"],
                    "arb": snap["arb_price"],
                    "total_lot": snap["total_lot"],
                    "total_val": snap["total_val"],
                    "avg_price": snap["avg_price"],
                    "level": lv.get("level"),
                    "bid_freq": lv.get("bid_freq"),
                    "bid_lot": lv.get("bid_lot"),
                    "bid_price": lv.get("bid_price"),
                    "ask_price": lv.get("ask_price"),
                    "ask_lot": lv.get("ask_lot"),
                    "ask_freq": lv.get("ask_freq"),
                }
            )
    return flat_rows
