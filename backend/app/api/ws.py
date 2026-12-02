"""WebSocket `/ws/live` endpoint streaming real-time Redis Pub/Sub events to the Dashboard."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from app.database import sanitize_ticker
from app.redis_client import (
    LIVE_CHANNEL,
    RT_STREAM_CHANNEL,
    get_recent_events,
    get_recent_running_trades_cache,
    get_redis,
)

router = APIRouter(tags=["Live WebSocket"])


def _filter_rt_trades(
    trades: list[dict],
    ticker_filter: str | None,
    min_lot: int,
    side_filter: str | None,
) -> list[dict]:
    out = []
    for t in trades:
        if ticker_filter and t.get("ticker") != ticker_filter:
            continue
        if int(t.get("lot") or 0) < min_lot:
            continue
        if side_filter and side_filter != "ALL" and t.get("side") != side_filter:
            continue
        out.append(t)
    return out


@router.websocket("/ws/live")
async def live_events_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    # Send initial recent backlog immediately
    backlog = await get_recent_events(limit=15)
    await websocket.send_text(json.dumps({"type": "BACKLOG", "events": backlog}))

    r = get_redis()
    pubsub = r.pubsub()
    await pubsub.subscribe(LIVE_CHANNEL)

    try:
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=3.0)
            if msg and msg.get("data"):
                await websocket.send_text(str(msg["data"]))
            else:
                await asyncio.sleep(0.5)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except Exception:
        pass
    finally:
        try:
            await pubsub.unsubscribe(LIVE_CHANNEL)
            await pubsub.close()
        except Exception:
            pass


@router.websocket("/ws/running-trade")
async def running_trade_ws(
    websocket: WebSocket,
    ticker: str | None = Query(default=None),
    min_lot: int = Query(default=1, ge=1),
    side: str | None = Query(default=None),
) -> None:
    await websocket.accept()

    clean_ticker: str | None = None
    if ticker and ticker.strip():
        try:
            clean_ticker = sanitize_ticker(ticker)
        except ValueError:
            clean_ticker = None
    clean_side = side.strip().upper() if side and side.strip() else None

    backlog = await get_recent_running_trades_cache(limit=80)
    filtered_backlog = _filter_rt_trades(backlog, clean_ticker, min_lot, clean_side)
    await websocket.send_text(json.dumps({"type": "RT_BACKLOG", "trades": filtered_backlog}))

    r = get_redis()
    pubsub = r.pubsub()
    await pubsub.subscribe(RT_STREAM_CHANNEL)

    try:
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.5)
            if msg and msg.get("data"):
                try:
                    parsed = json.loads(str(msg["data"]))
                    trades = parsed.get("trades") or []
                    filtered = _filter_rt_trades(trades, clean_ticker, min_lot, clean_side)
                    if filtered:
                        await websocket.send_text(
                            json.dumps({"type": "RT_BATCH", "trades": filtered})
                        )
                except Exception:
                    pass
            else:
                await asyncio.sleep(0.15)
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except Exception:
        pass
    finally:
        try:
            await pubsub.unsubscribe(RT_STREAM_CHANNEL)
            await pubsub.close()
        except Exception:
            pass
