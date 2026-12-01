"""FastAPI Main Application Entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth_routes import router as auth_router
from app.api.broksum import router as broksum_router
from app.api.jobs import router as jobs_router
from app.api.orderbook import router as orderbook_router
from app.api.overview import router as overview_router
from app.api.settings_routes import router as settings_router
from app.api.ws import router as ws_router
from app.auth.jwt_manager import store_jwt_token
from app.collectors.orderbook_collector import orderbook_engine
from app.collectors.stockbit_client import stockbit_client
from app.config import AppConfig, settings
from app.database import AsyncSessionLocal, engine
from app.models import SystemSetting


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    # Restore runtime config from DB if previously updated via UI
    try:
        async with AsyncSessionLocal() as session:
            saved = await session.get(SystemSetting, "runtime_config")
            if saved and isinstance(saved.value, dict):
                restored = AppConfig.model_validate(saved.value)
                settings.broksum = restored.broksum
                settings.orderbook = restored.orderbook
                settings.workers = restored.workers
                settings.stockbit = restored.stockbit

            if settings.initial_jwt:
                try:
                    await store_jwt_token(session, settings.initial_jwt, source="ENV_INIT")
                except Exception:
                    pass
    except Exception:
        pass

    yield

    await orderbook_engine.stop()
    await stockbit_client.close()
    await engine.dispose()


app = FastAPI(
    title="Stockbit IDX Data Capture API",
    description="Broker Summary Multi-Worker & Dynamic Orderbook Capture Engine",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(overview_router)
app.include_router(broksum_router)
app.include_router(orderbook_router)
app.include_router(jobs_router)
app.include_router(auth_router)
app.include_router(settings_router)
app.include_router(ws_router)


@app.get("/api/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "healthy", "timezone": settings.timezone}
