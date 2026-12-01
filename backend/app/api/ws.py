"""WebSocket `/ws/live` endpoint streaming real-time Redis Pub/Sub events to the Dashboard."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.redis_client import LIVE_CHANNEL, get_recent_events, get_redis

router = APIRouter(tags=["Live WebSocket"])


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
