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


async def acquire_rate_limit_slot(max_per_sec: int | None = None) -> None:
    """Global distributed sliding-second rate limiter across all async workers."""
    limit = max_per_sec or settings.stockbit.rate_limit.max_requests_per_second
    r = get_redis()
    while True:
        now_sec = int(time.time())
        bucket_key = f"{RATE_LIMIT_KEY}:{now_sec}"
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
