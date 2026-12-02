"""Async SQLAlchemy PostgreSQL engine, session factory, and dynamic per-ticker Orderbook table manager."""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from datetime import date, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

TICKER_RE = re.compile(r"^[A-Z0-9]{2,12}$")
RT_PARTITION_RE = re.compile(r"^running_trades_(\d{8})$")

engine = create_async_engine(
    settings.database_url,
    pool_size=20,
    max_overflow=30,
    pool_pre_ping=True,
    echo=False,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


def sanitize_ticker(ticker: str) -> str:
    """Strictly validate ticker code to guarantee SQL-injection-free table identifiers."""
    cleaned = ticker.strip().upper().replace("-", "")
    if not TICKER_RE.match(cleaned):
        raise ValueError(f"Invalid ticker format: {ticker!r}")
    return cleaned


def orderbook_table_name(ticker: str) -> str:
    """Return isolated per-ticker table name inside the `orderbook` schema."""
    safe = sanitize_ticker(ticker).lower()
    return f"ob_{safe}"


def orderbook_qualified_table(ticker: str) -> str:
    """Return fully qualified `orderbook.ob_<ticker>` identifier."""
    return f"orderbook.{orderbook_table_name(ticker)}"


async def ensure_orderbook_table(session: AsyncSession, ticker: str) -> str:
    """Create `orderbook.ob_<ticker>` from `orderbook._template_ob` if not already present."""
    qtable = orderbook_qualified_table(ticker)
    await session.execute(
        text(f"CREATE TABLE IF NOT EXISTS {qtable} (LIKE orderbook._template_ob INCLUDING ALL)")
    )
    return qtable


async def list_orderbook_tables(session: AsyncSession) -> list[dict[str, Any]]:
    """List all dynamic per-ticker orderbook tables with live row count and storage size."""
    sql = text(
        """
        SELECT
            t.tablename AS table_name,
            UPPER(SUBSTRING(t.tablename FROM 4)) AS ticker,
            pg_total_relation_size(quote_ident('orderbook') || '.' || quote_ident(t.tablename)) AS size_bytes,
            pg_size_pretty(pg_total_relation_size(quote_ident('orderbook') || '.' || quote_ident(t.tablename))) AS size_pretty
        FROM pg_tables t
        WHERE t.schemaname = 'orderbook'
          AND t.tablename LIKE 'ob_%'
        ORDER BY t.tablename ASC
        """
    )
    res = await session.execute(sql)
    rows = res.mappings().all()
    results: list[dict[str, Any]] = []
    for row in rows:
        tname = row["table_name"]
        # Exact count & latest timestamp per ticker table
        stat_res = await session.execute(
            text(
                f"SELECT COUNT(*)::bigint AS cnt, MAX(captured_at) AS last_captured, "
                f"MAX(depth_captured) AS last_depth FROM orderbook.{tname}"
            )
        )
        stat = stat_res.mappings().first() or {}
        results.append(
            {
                "ticker": row["ticker"],
                "table_name": f"orderbook.{tname}",
                "row_count": int(stat.get("cnt") or 0),
                "size_bytes": int(row["size_bytes"] or 0),
                "size_pretty": row["size_pretty"],
                "last_captured": stat.get("last_captured").isoformat()
                if stat.get("last_captured")
                else None,
                "last_depth": stat.get("last_depth"),
            }
        )
    return results


def running_trade_partition_name(target_date: date) -> str:
    """Return validated fully qualified daily partition name `public.running_trades_YYYYMMDD`."""
    suffix = target_date.strftime("%Y%m%d")
    tname = f"running_trades_{suffix}"
    if not RT_PARTITION_RE.match(tname):
        raise ValueError(f"Invalid partition date: {target_date!r}")
    return f"public.{tname}"


async def ensure_runtime_schema() -> None:
    """Idempotently migrate live PostgreSQL schema without touching existing pg_data."""
    ddl_statements = [
        "ALTER TABLE public.tickers ADD COLUMN IF NOT EXISTS track_running_trade BOOLEAN NOT NULL DEFAULT FALSE",
        "CREATE INDEX IF NOT EXISTS idx_tickers_running_trade ON public.tickers (track_running_trade) WHERE track_running_trade = TRUE",
        """
        CREATE TABLE IF NOT EXISTS public.running_trades (
            trade_date      DATE NOT NULL,
            executed_at     TIMESTAMPTZ NOT NULL,
            ticker          VARCHAR(12) NOT NULL,
            trade_number    BIGINT NOT NULL,
            stockbit_id     BIGINT,
            price           INTEGER NOT NULL,
            lot             BIGINT NOT NULL,
            trade_val       NUMERIC(20, 2) NOT NULL,
            side            VARCHAR(10) NOT NULL,
            change_pct      NUMERIC(8, 2) NOT NULL DEFAULT 0,
            market_type     VARCHAR(8) NOT NULL DEFAULT 'RG',
            buyer_broker    VARCHAR(6),
            seller_broker   VARCHAR(6),
            buyer_type      VARCHAR(12),
            seller_type     VARCHAR(12),
            captured_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (trade_date, ticker, trade_number)
        ) PARTITION BY RANGE (trade_date)
        """,
        "CREATE INDEX IF NOT EXISTS idx_rt_date_exec_desc ON public.running_trades (trade_date, executed_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_rt_ticker_date_exec_desc ON public.running_trades (ticker, trade_date, executed_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_rt_date_lot_desc ON public.running_trades (trade_date, lot DESC)",
        "CREATE TABLE IF NOT EXISTS public.running_trades_default PARTITION OF public.running_trades DEFAULT",
    ]
    async with AsyncSessionLocal() as session:
        for stmt in ddl_statements:
            await session.execute(text(stmt))
        rt_cnt = await session.scalar(
            text("SELECT COUNT(*)::int FROM public.tickers WHERE track_running_trade = TRUE")
        )
        if not rt_cnt:
            await session.execute(
                text("UPDATE public.tickers SET track_running_trade = TRUE WHERE is_lq45 = TRUE")
            )
        await session.commit()


async def ensure_running_trade_partition(session: AsyncSession, target_date: date) -> str:
    """Create daily partition `public.running_trades_YYYYMMDD` if not already present."""
    qpart = running_trade_partition_name(target_date)
    start_str = target_date.isoformat()
    end_str = (target_date + timedelta(days=1)).isoformat()
    await session.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS {qpart} "
            f"PARTITION OF public.running_trades "
            f"FOR VALUES FROM ('{start_str}') TO ('{end_str}')"
        )
    )
    return qpart


async def list_running_trade_partitions(session: AsyncSession) -> list[dict[str, Any]]:
    """List child partitions of `public.running_trades` with row counts, distinct tickers, and storage sizes."""
    sql = text(
        """
        SELECT
            c.relname AS table_name,
            pg_total_relation_size(c.oid) AS size_bytes,
            pg_size_pretty(pg_total_relation_size(c.oid)) AS size_pretty
        FROM pg_inherits i
        JOIN pg_class p ON p.oid = i.inhparent
        JOIN pg_namespace n ON n.oid = p.relnamespace
        JOIN pg_class c ON c.oid = i.inhrelid
        WHERE n.nspname = 'public'
          AND p.relname = 'running_trades'
        ORDER BY c.relname DESC
        """
    )
    rows = (await session.execute(sql)).mappings().all()
    results: list[dict[str, Any]] = []
    for row in rows:
        tname = str(row["table_name"])
        m = RT_PARTITION_RE.match(tname)
        if m:
            ymd = m.group(1)
            trade_date_label = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
        elif tname == "running_trades_default":
            trade_date_label = "DEFAULT"
        else:
            continue

        stat_res = await session.execute(
            text(
                f"SELECT COUNT(*)::bigint AS cnt, "
                f"COUNT(DISTINCT ticker)::int AS distinct_tickers, "
                f"MAX(executed_at) AS last_executed_at "
                f"FROM public.{tname}"
            )
        )
        stat = stat_res.mappings().first() or {}
        results.append(
            {
                "partition_name": f"public.{tname}",
                "trade_date": trade_date_label,
                "row_count": int(stat.get("cnt") or 0),
                "distinct_tickers": int(stat.get("distinct_tickers") or 0),
                "size_bytes": int(row["size_bytes"] or 0),
                "size_pretty": row["size_pretty"],
                "last_executed_at": stat.get("last_executed_at").isoformat()
                if stat.get("last_executed_at")
                else None,
            }
        )
    return results


async def prune_old_running_trade_partitions(
    session: AsyncSession,
    retention_days: int,
    reference_date: date,
) -> list[str]:
    """Drop daily partitions strictly older than `reference_date - retention_days`."""
    cutoff = reference_date - timedelta(days=max(1, retention_days))
    partitions = await list_running_trade_partitions(session)
    dropped: list[str] = []
    for part in partitions:
        td_str = part["trade_date"]
        if td_str == "DEFAULT":
            continue
        try:
            part_date = date.fromisoformat(td_str)
        except ValueError:
            continue
        if part_date < cutoff:
            qpart = running_trade_partition_name(part_date)
            await session.execute(text(f"DROP TABLE IF EXISTS {qpart}"))
            dropped.append(qpart)
    if dropped:
        await session.commit()
    return dropped
