"""Async SQLAlchemy PostgreSQL engine, session factory, and dynamic per-ticker Orderbook table manager."""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

TICKER_RE = re.compile(r"^[A-Z0-9]{2,12}$")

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
