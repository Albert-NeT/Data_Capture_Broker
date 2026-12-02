"""
High-Throughput Running Trade (Time & Sales) Collector, Micro-Batching Buffer,
Partitioned Storage Analytics, and Truncate Lifecycle Manager.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.collectors.stockbit_client import stockbit_client
from app.config import settings
from app.database import (
    AsyncSessionLocal,
    ensure_running_trade_partition,
    list_running_trade_partitions,
    running_trade_partition_name,
    sanitize_ticker,
)
from app.models import RunningTrade, Ticker
from app.redis_client import (
    RUNNING_TRADE_ACTIVE_KEY,
    RUNNING_TRADE_STATS_KEY,
    clear_running_trades_cache,
    get_redis,
    publish_event,
    publish_running_trades,
)

logger = logging.getLogger("running_trade_collector")

MAX_SYMBOLS_PER_POLL = 35


def _chunk_list(items: list[str], size: int) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


class RunningTradeEngine:
    def __init__(self) -> None:
        self._poll_task: asyncio.Task[None] | None = None
        self._flush_task: asyncio.Task[None] | None = None
        self._running: bool = False
        self._allow_simulation: bool = False
        self._explicit_tickers: list[str] | None = None

        self._buffer: list[dict[str, Any]] = []
        self._buffer_lock = asyncio.Lock()
        self._flush_lock = asyncio.Lock()

        self._high_water_date: date | None = None
        self._high_water: dict[str, int] = {}
        self._ensured_partitions: set[date] = set()

        self._stats: dict[str, Any] = {
            "cycles": 0,
            "trades_fetched": 0,
            "rows_inserted": 0,
            "duplicates_skipped": 0,
            "batches_flushed": 0,
            "errors": 0,
            "is_open_market": False,
            "last_flush_at": None,
            "started_at": None,
            "last_error": None,
        }

    @property
    def is_running(self) -> bool:
        return self._running and self._poll_task is not None and not self._poll_task.done()

    def get_runtime_stats(self) -> dict[str, Any]:
        return {
            "is_running": self.is_running,
            "scope": settings.running_trade.scope,
            "min_lot": settings.running_trade.min_lot,
            "poll_interval_sec": settings.running_trade.poll_interval_sec,
            "flush_interval_ms": settings.running_trade.flush_interval_ms,
            "retention_days": settings.running_trade.retention_days,
            "max_rps": settings.running_trade.max_rps,
            "buffered_count": len(self._buffer),
            "simulation_fallback": self._allow_simulation,
            **self._stats,
        }

    async def _mirror_stats(self) -> None:
        try:
            r = get_redis()
            if self.is_running:
                await r.set(RUNNING_TRADE_ACTIVE_KEY, "1", ex=30)
            else:
                await r.delete(RUNNING_TRADE_ACTIVE_KEY)
            await r.set(RUNNING_TRADE_STATS_KEY, json.dumps(self.get_runtime_stats()), ex=60)
        except Exception:
            pass

    async def get_target_tickers(self, explicit: list[str] | None = None) -> list[str]:
        if explicit:
            return [sanitize_ticker(t) for t in explicit if t.strip()]
        async with AsyncSessionLocal() as session:
            stmt = select(Ticker.ticker).where(Ticker.is_active.is_(True))
            if settings.running_trade.scope == "watchlist":
                stmt = stmt.where(Ticker.track_running_trade.is_(True))
            stmt = stmt.order_by(Ticker.ticker.asc())
            rows = (await session.scalars(stmt)).all()
            return [sanitize_ticker(r) for r in rows]

    def _reset_high_water_if_new_day(self, today_wita: date) -> None:
        if self._high_water_date != today_wita:
            self._high_water.clear()
            self._high_water_date = today_wita

    async def _fetch_chunk_incremental(
        self,
        chunk_key: str,
        symbols: list[str] | None,
        min_lot: int,
        allow_simulation: bool,
    ) -> tuple[bool, list[dict[str, Any]]]:
        prev_hw = self._high_water.get(chunk_key)
        max_pages = max(1, settings.running_trade.max_pages_per_cycle)
        cursor: int | None = None
        collected: list[dict[str, Any]] = []
        is_open = False
        max_seen_tn = prev_hw or 0

        for page in range(max_pages):
            res = await stockbit_client.fetch_running_trades(
                symbols=symbols,
                min_lot=min_lot,
                limit=100,
                cursor_trade_number=cursor,
                allow_simulation=allow_simulation,
            )
            is_open = bool(res.get("is_open_market", False))
            batch: list[dict[str, Any]] = res.get("trades") or []
            if not batch:
                break

            page_min_tn = min(int(t["trade_number"]) for t in batch)
            page_max_tn = max(int(t["trade_number"]) for t in batch)
            if page_max_tn > max_seen_tn:
                max_seen_tn = page_max_tn

            for trade in batch:
                tn = int(trade["trade_number"])
                if prev_hw is not None and tn <= prev_hw:
                    continue
                if int(trade["lot"]) >= min_lot:
                    collected.append(trade)

            # Stop early on initial fetch, partial page, or once we reached previous high-water mark
            if prev_hw is None or len(batch) < 95 or page_min_tn <= prev_hw:
                break
            cursor = page_min_tn

        if max_seen_tn > 0:
            self._high_water[chunk_key] = max_seen_tn

        return is_open, collected

    async def capture_cycle_once(
        self,
        tickers: list[str] | None = None,
        scope: str | None = None,
        min_lot: int | None = None,
        allow_simulation: bool = False,
        flush_immediately: bool = False,
    ) -> dict[str, Any]:
        wita_today = datetime.now(ZoneInfo(settings.timezone)).date()
        self._reset_high_water_if_new_day(wita_today)

        eff_scope = scope or settings.running_trade.scope
        eff_min_lot = max(1, min_lot if min_lot is not None else settings.running_trade.min_lot)

        chunks: list[tuple[str, list[str] | None]] = []
        polled_count = 0
        if tickers:
            cleaned = [sanitize_ticker(t) for t in tickers if t.strip()]
            polled_count = len(cleaned)
            for idx, ch in enumerate(_chunk_list(cleaned, MAX_SYMBOLS_PER_POLL)):
                chunks.append((f"EXPLICIT:{idx}:{','.join(ch[:3])}", ch))
        elif eff_scope == "all_active":
            chunks.append(("__GLOBAL__", None))
            polled_count = 0
        else:
            targets = await self.get_target_tickers(None)
            polled_count = len(targets)
            for idx, ch in enumerate(_chunk_list(targets, MAX_SYMBOLS_PER_POLL)):
                chunks.append((f"WL:{idx}:{','.join(ch[:3])}", ch))

        if not chunks:
            self._stats["cycles"] += 1
            await self._mirror_stats()
            return {
                "tickers_polled": 0,
                "fetched": 0,
                "inserted": 0,
                "is_open_market": self._stats["is_open_market"],
            }

        sem = asyncio.Semaphore(min(4, len(chunks)))
        all_new: list[dict[str, Any]] = []
        any_open = False

        async def _poll_one(key: str, syms: list[str] | None) -> None:
            nonlocal any_open
            async with sem:
                open_flag, items = await self._fetch_chunk_incremental(
                    chunk_key=key,
                    symbols=syms,
                    min_lot=eff_min_lot,
                    allow_simulation=allow_simulation,
                )
                if open_flag:
                    any_open = True
                all_new.extend(items)

        await asyncio.gather(*(_poll_one(k, s) for k, s in chunks))

        deduped_map: dict[tuple[date, str, int], dict[str, Any]] = {}
        for item in all_new:
            pk = (item["trade_date"], item["ticker"], int(item["trade_number"]))
            deduped_map[pk] = item

        ordered = sorted(
            deduped_map.values(),
            key=lambda t: (int(t["trade_number"]), t["executed_at"]),
            reverse=True,
        )

        if ordered:
            async with self._buffer_lock:
                self._buffer.extend(ordered)
            self._stats["trades_fetched"] += len(ordered)
            await publish_running_trades(ordered)

        self._stats["cycles"] += 1
        self._stats["is_open_market"] = any_open
        self._stats["last_error"] = None

        inserted_now = 0
        if flush_immediately:
            inserted_now = await self.flush_buffer()

        await self._mirror_stats()
        return {
            "tickers_polled": polled_count,
            "scope": eff_scope,
            "fetched": len(ordered),
            "inserted": inserted_now,
            "is_open_market": any_open,
        }

    async def flush_buffer(self) -> int:
        async with self._flush_lock:
            async with self._buffer_lock:
                if not self._buffer:
                    return 0
                raw_batch = self._buffer[:]
                self._buffer.clear()

            # Deduplicate in memory on composite PK before PostgreSQL upsert
            dedup: dict[tuple[date, str, int], dict[str, Any]] = {}
            for row in raw_batch:
                pk = (row["trade_date"], row["ticker"], int(row["trade_number"]))
                dedup[pk] = row
            rows = list(dedup.values())
            if not rows:
                return 0

            distinct_dates = sorted({r["trade_date"] for r in rows})
            chunk_size = max(50, min(500, settings.workers.db_batch_size))
            total_inserted = 0
            total_dups = 0

            try:
                async with AsyncSessionLocal() as session:
                    for td in distinct_dates:
                        if td not in self._ensured_partitions:
                            await ensure_running_trade_partition(session, td)
                            self._ensured_partitions.add(td)

                    for i in range(0, len(rows), chunk_size):
                        slice_rows = rows[i : i + chunk_size]
                        stmt = (
                            pg_insert(RunningTrade)
                            .values(slice_rows)
                            .on_conflict_do_nothing(
                                index_elements=["trade_date", "ticker", "trade_number"]
                            )
                        )
                        res = await session.execute(stmt)
                        ins = max(0, int(res.rowcount or 0))
                        total_inserted += ins
                        total_dups += max(0, len(slice_rows) - ins)

                    await session.commit()
            except Exception as exc:
                self._stats["errors"] += 1
                self._stats["last_error"] = str(exc)[:300]
                logger.exception("Gagal melakukan flush batch Running Trade: %s", exc)
                # Re-queue failed batch up to cap to prevent unbounded memory growth
                async with self._buffer_lock:
                    if len(self._buffer) < 10000:
                        self._buffer = rows + self._buffer
                return 0

            self._stats["rows_inserted"] += total_inserted
            self._stats["duplicates_skipped"] += total_dups
            self._stats["batches_flushed"] += 1
            self._stats["last_flush_at"] = datetime.now(timezone.utc).isoformat()
            return total_inserted

    async def _poll_loop(self) -> None:
        while self._running:
            try:
                await self.capture_cycle_once(
                    tickers=self._explicit_tickers,
                    scope=settings.running_trade.scope,
                    min_lot=settings.running_trade.min_lot,
                    allow_simulation=self._allow_simulation,
                    flush_immediately=False,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._stats["errors"] += 1
                self._stats["last_error"] = str(exc)[:300]
                logger.warning("Siklus polling Running Trade gagal: %s", exc)
                await self._mirror_stats()
                await asyncio.sleep(2.0)
                continue
            await asyncio.sleep(max(0.5, settings.running_trade.poll_interval_sec))

    async def _flush_loop(self) -> None:
        while self._running:
            try:
                await self.flush_buffer()
                await self._mirror_stats()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Loop flush Running Trade error: %s", exc)
            await asyncio.sleep(max(0.1, settings.running_trade.flush_interval_ms / 1000.0))

    async def start(
        self,
        tickers: list[str] | None = None,
        scope: str | None = None,
        min_lot: int | None = None,
        allow_simulation: bool = False,
    ) -> dict[str, Any]:
        if scope is not None:
            settings.running_trade.scope = scope
        if min_lot is not None:
            settings.running_trade.min_lot = max(1, min_lot)
        self._explicit_tickers = [sanitize_ticker(t) for t in tickers if t.strip()] if tickers else None
        self._allow_simulation = allow_simulation

        if self.is_running:
            await self._mirror_stats()
            return self.get_runtime_stats()

        self._running = True
        self._stats["started_at"] = datetime.now(timezone.utc).isoformat()
        self._poll_task = asyncio.create_task(self._poll_loop())
        self._flush_task = asyncio.create_task(self._flush_loop())
        await self._mirror_stats()

        await publish_event(
            "RUNNING_TRADE_STARTED",
            f"Perekaman Running Trade aktif (Scope: {settings.running_trade.scope}, Min Lot: {settings.running_trade.min_lot}).",
            level="success",
        )
        return self.get_runtime_stats()

    async def stop(self) -> dict[str, Any]:
        was_running = self._running
        self._running = False
        for task in (self._poll_task, self._flush_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._poll_task = None
        self._flush_task = None

        await self.flush_buffer()
        await self._mirror_stats()
        if was_running:
            await publish_event(
                "RUNNING_TRADE_STOPPED",
                "Perekaman Running Trade dihentikan dan seluruh buffer tersimpan.",
                level="info",
            )
        return self.get_runtime_stats()


running_trade_engine = RunningTradeEngine()


async def get_recent_running_trades(
    session: AsyncSession,
    ticker: str | None = None,
    trade_date: date | None = None,
    side: str | None = None,
    min_lot: int = 1,
    limit: int = 150,
) -> list[dict[str, Any]]:
    stmt = select(RunningTrade)
    if ticker:
        stmt = stmt.where(RunningTrade.ticker == sanitize_ticker(ticker))
    if trade_date:
        stmt = stmt.where(RunningTrade.trade_date == trade_date)
    if side and side.upper() in {"BUY", "SELL"}:
        stmt = stmt.where(RunningTrade.side == side.upper())
    if min_lot > 1:
        stmt = stmt.where(RunningTrade.lot >= min_lot)

    stmt = stmt.order_by(RunningTrade.executed_at.desc(), RunningTrade.trade_number.desc()).limit(
        max(1, min(1000, limit))
    )
    rows = (await session.scalars(stmt)).all()
    return [
        {
            "trade_date": r.trade_date.isoformat(),
            "executed_at": r.executed_at.isoformat(),
            "trade_number": r.trade_number,
            "ticker": r.ticker,
            "price": r.price,
            "change_pct": float(r.change_pct),
            "lot": r.lot,
            "trade_val": float(r.trade_val),
            "side": r.side,
            "market_type": r.market_type,
            "buyer_broker": r.buyer_broker,
            "seller_broker": r.seller_broker,
        }
        for r in rows
    ]


async def get_running_trade_analytics(
    session: AsyncSession,
    trade_date: date | None = None,
    ticker: str | None = None,
    min_whale_lot: int = 500,
) -> dict[str, Any]:
    target_date = trade_date
    if target_date is None:
        max_td = await session.scalar(text("SELECT MAX(trade_date) FROM public.running_trades"))
        target_date = max_td or datetime.now(ZoneInfo(settings.timezone)).date()

    clean_ticker = sanitize_ticker(ticker) if ticker and ticker.strip() else None
    params: dict[str, Any] = {"td": target_date, "whale_lot": max(1, min_whale_lot)}
    ticker_filter = ""
    if clean_ticker:
        ticker_filter = "AND ticker = :tk"
        params["tk"] = clean_ticker

    summary_sql = text(
        f"""
        SELECT
            COUNT(*)::bigint AS total_trades,
            COALESCE(SUM(lot) FILTER (WHERE side = 'BUY'), 0)::bigint AS buy_lot,
            COALESCE(SUM(lot) FILTER (WHERE side = 'SELL'), 0)::bigint AS sell_lot,
            COALESCE(SUM(trade_val) FILTER (WHERE side = 'BUY'), 0)::numeric AS buy_val,
            COALESCE(SUM(trade_val) FILTER (WHERE side = 'SELL'), 0)::numeric AS sell_val,
            COALESCE(SUM(lot), 0)::bigint AS total_lot,
            COALESCE(SUM(trade_val), 0)::numeric AS total_val,
            COUNT(*) FILTER (WHERE lot >= :whale_lot)::bigint AS whale_trades_count
        FROM public.running_trades
        WHERE trade_date = :td {ticker_filter}
        """
    )
    sum_row = (await session.execute(summary_sql, params)).mappings().first() or {}

    buy_lot = int(sum_row.get("buy_lot") or 0)
    sell_lot = int(sum_row.get("sell_lot") or 0)
    buy_val = float(sum_row.get("buy_val") or 0)
    sell_val = float(sum_row.get("sell_val") or 0)
    total_lot = int(sum_row.get("total_lot") or 0)
    total_val = float(sum_row.get("total_val") or 0)
    gross_side_val = buy_val + sell_val
    haka_ratio = round((buy_val / gross_side_val) * 100.0, 1) if gross_side_val > 0 else 50.0
    vwap = round(total_val / (total_lot * 100.0), 2) if total_lot > 0 else 0.0

    screener_sql = text(
        """
        SELECT
            ticker,
            (ARRAY_AGG(price ORDER BY executed_at DESC, trade_number DESC))[1]::int AS last_price,
            COALESCE(SUM(lot) FILTER (WHERE side = 'BUY'), 0)::bigint AS buy_lot,
            COALESCE(SUM(lot) FILTER (WHERE side = 'SELL'), 0)::bigint AS sell_lot,
            COALESCE(SUM(trade_val) FILTER (WHERE side = 'BUY'), 0)::numeric AS buy_val,
            COALESCE(SUM(trade_val) FILTER (WHERE side = 'SELL'), 0)::numeric AS sell_val,
            COUNT(*)::bigint AS freq
        FROM public.running_trades
        WHERE trade_date = :td
        GROUP BY ticker
        ORDER BY ABS(
            COALESCE(SUM(trade_val) FILTER (WHERE side = 'BUY'), 0)
            - COALESCE(SUM(trade_val) FILTER (WHERE side = 'SELL'), 0)
        ) DESC,
        COALESCE(SUM(trade_val), 0) DESC
        LIMIT 20
        """
    )
    screener_rows = (await session.execute(screener_sql, {"td": target_date})).mappings().all()
    screener: list[dict[str, Any]] = []
    for r in screener_rows:
        b_lot = int(r["buy_lot"] or 0)
        s_lot = int(r["sell_lot"] or 0)
        b_val = float(r["buy_val"] or 0)
        s_val = float(r["sell_val"] or 0)
        tot_v = b_val + s_val
        screener.append(
            {
                "ticker": r["ticker"],
                "last_price": int(r["last_price"] or 0),
                "buy_lot": b_lot,
                "sell_lot": s_lot,
                "net_lot": b_lot - s_lot,
                "buy_val": b_val,
                "sell_val": s_val,
                "net_val": b_val - s_val,
                "haka_pct": round((b_val / tot_v) * 100.0, 1) if tot_v > 0 else 50.0,
                "freq": int(r["freq"] or 0),
            }
        )

    focus_ticker = clean_ticker or (screener[0]["ticker"] if screener else None)
    trade_book: list[dict[str, Any]] = []
    if focus_ticker:
        tb_sql = text(
            """
            SELECT
                price::int AS price,
                COALESCE(SUM(lot) FILTER (WHERE side = 'BUY'), 0)::bigint AS buy_lot,
                COALESCE(SUM(lot) FILTER (WHERE side = 'SELL'), 0)::bigint AS sell_lot,
                COALESCE(SUM(lot), 0)::bigint AS total_lot,
                COUNT(*)::bigint AS freq
            FROM public.running_trades
            WHERE trade_date = :td AND ticker = :tk
            GROUP BY price
            ORDER BY price DESC
            LIMIT 25
            """
        )
        tb_rows = (
            await session.execute(tb_sql, {"td": target_date, "tk": focus_ticker})
        ).mappings().all()
        trade_book = [
            {
                "price": int(r["price"]),
                "buy_lot": int(r["buy_lot"] or 0),
                "sell_lot": int(r["sell_lot"] or 0),
                "total_lot": int(r["total_lot"] or 0),
                "freq": int(r["freq"] or 0),
            }
            for r in tb_rows
        ]

    return {
        "summary": {
            "trade_date": target_date.isoformat(),
            "ticker": clean_ticker,
            "total_trades": int(sum_row.get("total_trades") or 0),
            "buy_lot": buy_lot,
            "sell_lot": sell_lot,
            "net_lot": buy_lot - sell_lot,
            "buy_val": buy_val,
            "sell_val": sell_val,
            "net_val": buy_val - sell_val,
            "haka_ratio_pct": haka_ratio,
            "vwap": vwap,
            "whale_trades_count": int(sum_row.get("whale_trades_count") or 0),
        },
        "screener": screener,
        "trade_book_ticker": focus_ticker,
        "trade_book": trade_book,
    }


async def export_running_trades_rows(
    session: AsyncSession,
    ticker: str | None = None,
    trade_date: date | None = None,
    min_lot: int = 1,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    rows = await get_recent_running_trades(
        session=session,
        ticker=ticker,
        trade_date=trade_date,
        min_lot=min_lot,
        limit=max(1, min(20000, limit)),
    )
    return rows


async def truncate_running_trades(
    session: AsyncSession,
    trade_date: date | None = None,
    ticker: str | None = None,
    all_partitions: bool = False,
) -> dict[str, Any]:
    dropped_or_cleared: list[str] = []
    clean_ticker = sanitize_ticker(ticker) if ticker and ticker.strip() else None

    if all_partitions:
        parts = await list_running_trade_partitions(session)
        for p in parts:
            td_label = p["trade_date"]
            if td_label == "DEFAULT":
                await session.execute(text("TRUNCATE TABLE public.running_trades_default"))
                dropped_or_cleared.append("public.running_trades_default")
            else:
                try:
                    p_date = date.fromisoformat(td_label)
                    qpart = running_trade_partition_name(p_date)
                    await session.execute(text(f"DROP TABLE IF EXISTS {qpart}"))
                    dropped_or_cleared.append(qpart)
                except ValueError:
                    continue
        await session.commit()
        running_trade_engine._ensured_partitions.clear()
        running_trade_engine._high_water.clear()
        await clear_running_trades_cache()
        await publish_event(
            "RUNNING_TRADE_TRUNCATED",
            f"Seluruh partisi Running Trade ({len(dropped_or_cleared)} partisi) berhasil dibersihkan.",
            level="warning",
        )
        return {"mode": "all_partitions", "affected": dropped_or_cleared}

    if clean_ticker:
        stmt = delete(RunningTrade).where(RunningTrade.ticker == clean_ticker)
        if trade_date:
            stmt = stmt.where(RunningTrade.trade_date == trade_date)
        res = await session.execute(stmt)
        await session.commit()
        deleted_cnt = int(res.rowcount or 0)
        await clear_running_trades_cache()
        await publish_event(
            "RUNNING_TRADE_TRUNCATED",
            f"Menghapus {deleted_cnt} transaksi Running Trade untuk {clean_ticker}.",
            level="warning",
        )
        return {"mode": "ticker", "ticker": clean_ticker, "deleted_rows": deleted_cnt}

    if trade_date:
        qpart = running_trade_partition_name(trade_date)
        await session.execute(text(f"DROP TABLE IF EXISTS {qpart}"))
        await session.execute(delete(RunningTrade).where(RunningTrade.trade_date == trade_date))
        await session.commit()
        running_trade_engine._ensured_partitions.discard(trade_date)
        if running_trade_engine._high_water_date == trade_date:
            running_trade_engine._high_water.clear()
        await clear_running_trades_cache()
        await publish_event(
            "RUNNING_TRADE_TRUNCATED",
            f"Partisi Running Trade tanggal {trade_date.isoformat()} berhasil dihapus.",
            level="warning",
        )
        return {"mode": "partition", "trade_date": trade_date.isoformat(), "affected": [qpart]}

    return {"mode": "noop", "affected": []}
