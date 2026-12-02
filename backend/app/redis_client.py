"""Async Redis client for distributed rate limiting, per-ticker pause locks, job commands, and live Pub/Sub."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from typing import Any

import redis.asyncio as aioredis

from app.config import settings

LIVE_CHANNEL = "stockbit:live:events"
RECENT_EVENTS_KEY = "stockbit:live:recent"
ORDERBOOK_ACTIVE_KEY = "stockbit:orderbook:active"
ORDERBOOK_STATS_KEY = "stockbit:orderbook:stats"
RUNNING_TRADE_ACTIVE_KEY = "stockbit:running_trade:active"
RUNNING_TRADE_STATS_KEY = "stockbit:running_trade:stats"
RT_STREAM_CHANNEL = "stockbit:rt:stream"
RT_RECENT_KEY = "stockbit:rt:recent"
ENGINE_CMD_CHANNEL = "stockbit:engine:commands"
RATE_LIMIT_KEY = "stockbit:ratelimit:window"

_redis_pool: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    global _redis_pool
    if _redis_pool is None:
        _redis_pool = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=5,
        )
    return _redis_pool


async def publish_event(
    event_type: str,
    message: str,
    level: str = "info",
    payload: dict[str, Any] | None = None,
) -> None:
    """Broadcast real-time activity event to WebSocket subscribers and store in recent log list."""
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "type": event_type,
        "level": level,
        "message": message,
        "payload": payload or {},
    }
    encoded = json.dumps(event)
    try:
        r = get_redis()
        pipe = r.pipeline()
        pipe.lpush(RECENT_EVENTS_KEY, encoded)
        pipe.ltrim(RECENT_EVENTS_KEY, 0, 99)
        pipe.publish(LIVE_CHANNEL, encoded)
        await pipe.execute()
    except Exception:
        # Never crash collector workers if Redis Pub/Sub hiccups momentarily
        pass


async def get_recent_events(limit: int = 40) -> list[dict[str, Any]]:
    try:
        r = get_redis()
        items = await r.lrange(RECENT_EVENTS_KEY, 0, max(0, limit - 1))
        return [json.loads(item) for item in items]
    except Exception:
        return []


async def acquire_rate_limit_slot(
    max_per_sec: int | None = None,
    bucket: str = "default",
) -> None:
    """Global distributed sliding-second rate limiter partitioned by bucket."""
    limit = max_per_sec or settings.stockbit.rate_limit.max_requests_per_second
    r = get_redis()
    while True:
        now_sec = int(time.time())
        bucket_key = f"{RATE_LIMIT_KEY}:{bucket}:{now_sec}"
        try:
            current = await r.incr(bucket_key)
            if current == 1:
                await r.expire(bucket_key, 2)
            if current <= limit:
                return
        except Exception:
            # Fallback local throttle if Redis unavailable
            await asyncio.sleep(1.0 / max(1, limit))
            return
        # Sleep until next 150ms slice
        await asyncio.sleep(0.15)


def _serialize_rt_item(item: dict[str, Any]) -> dict[str, Any]:
    td = item.get("trade_date")
    ex = item.get("executed_at")
    return {
        "trade_date": td.isoformat() if hasattr(td, "isoformat") else str(td or ""),
        "executed_at": ex.isoformat() if hasattr(ex, "isoformat") else str(ex or ""),
        "trade_number": int(item.get("trade_number") or 0),
        "ticker": str(item.get("ticker") or ""),
        "price": int(item.get("price") or 0),
        "change_pct": float(item.get("change_pct") or 0),
        "lot": int(item.get("lot") or 0),
        "trade_val": float(item.get("trade_val") or 0),
        "side": str(item.get("side") or "NEUTRAL"),
        "market_type": str(item.get("market_type") or "RG"),
        "buyer_broker": item.get("buyer_broker") or None,
        "seller_broker": item.get("seller_broker") or None,
    }


async def publish_running_trades(trades: list[dict[str, Any]]) -> None:
    """Broadcast live Running Trade batch over dedicated RT Pub/Sub channel and rolling cache."""
    if not trades:
        return
    serialized = [_serialize_rt_item(t) for t in trades[:60]]
    msg_payload = json.dumps({"type": "RT_BATCH", "trades": serialized})
    try:
        r = get_redis()
        pipe = r.pipeline()
        # Push oldest-to-newest so index 0 in RT_RECENT_KEY remains the newest trade
        for entry in reversed(serialized):
            pipe.lpush(RT_RECENT_KEY, json.dumps(entry))
        pipe.ltrim(RT_RECENT_KEY, 0, 149)
        pipe.publish(RT_STREAM_CHANNEL, msg_payload)
        await pipe.execute()
    except Exception:
        pass


async def get_recent_running_trades_cache(limit: int = 80) -> list[dict[str, Any]]:
    try:
        r = get_redis()
        items = await r.lrange(RT_RECENT_KEY, 0, max(0, limit - 1))
        return [json.loads(item) for item in items]
    except Exception:
        return []


async def clear_running_trades_cache() -> None:
    try:
        r = get_redis()
        await r.delete(RT_RECENT_KEY)
    except Exception:
        pass


async def publish_engine_command(command: dict[str, Any]) -> None:
    """Publish engine control or settings-reload command across containers."""
    try:
        r = get_redis()
        await r.publish(ENGINE_CMD_CHANNEL, json.dumps(command))
    except Exception:
        pass


async def acquire_ticker_truncate_lock(ticker: str, ttl_sec: int = 10) -> None:
    """Signal active Orderbook workers to pause inserts on a specific ticker before TRUNCATE."""
    r = get_redis()
    await r.set(f"stockbit:ob:pause:{ticker.upper()}", "1", ex=ttl_sec)
    # Wait briefly (<80ms) so any in-flight single batch insert for this ticker finishes cleanly
    await asyncio.sleep(0.08)


async def release_ticker_truncate_lock(ticker: str) -> None:
    r = get_redis()
    await r.delete(f"stockbit:ob:pause:{ticker.upper()}")


async def is_ticker_paused(ticker: str) -> bool:
    try:
        r = get_redis()
        return bool(await r.exists(f"stockbit:ob:pause:{ticker.upper()}"))
    except Exception:
        return False
