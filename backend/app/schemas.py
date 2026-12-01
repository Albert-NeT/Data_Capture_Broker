"""Pydantic v2 API request and response schemas."""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field


class HistoricalJobRequest(BaseModel):
    days: int = Field(default=30, ge=1, le=365, description="Jumlah hari bursa ke belakang (x hari)")
    tickers: list[str] | None = Field(
        default=None, description="Kosongkan untuk mengambil SELURUH ticker aktif BEI"
    )
    market_type: str = Field(default="RG")
    investor_type: str = Field(default="ALL")
    use_simulation_if_no_jwt: bool = Field(default=False)


class EodJobRequest(BaseModel):
    target_date: date | None = Field(
        default=None, description="Tanggal penutupan bursa (default: hari ini WITA)"
    )
    skip_readiness_probe: bool = Field(default=False)
    use_simulation_if_no_jwt: bool = Field(default=False)


class OrderbookControlRequest(BaseModel):
    action: str = Field(..., pattern="^(start|stop|capture_once)$")
    max_levels: int | None = Field(default=None, ge=1, le=12)
    tickers: list[str] | None = None
    use_simulation_if_no_jwt: bool = Field(default=False)


class WatchlistToggleRequest(BaseModel):
    tickers: list[str]
    track_orderbook: bool = True


class ManualJwtRequest(BaseModel):
    token: str = Field(..., min_length=20)
    account_label: str | None = "Manual UI Token"


class SettingsUpdateRequest(BaseModel):
    default_historical_days: int | None = Field(default=None, ge=1, le=365)
    eod_cron_wita: str | None = None
    retention_mode: str | None = Field(default=None, pattern="^(permanent|staging_manual_truncate)$")
    orderbook_max_levels: int | None = Field(default=None, ge=1, le=12)
    orderbook_poll_interval_sec: float | None = Field(default=None, ge=0.5, le=60.0)
    orderbook_deduplicate: bool | None = None
    orderbook_scope: str | None = Field(default=None, pattern="^(watchlist|all_active)$")
    broksum_concurrency: int | None = Field(default=None, ge=1, le=50)
    orderbook_concurrency: int | None = Field(default=None, ge=1, le=50)
    max_requests_per_second: int | None = Field(default=None, ge=1, le=50)


class GenericStatusResponse(BaseModel):
    ok: bool
    message: str
    data: dict[str, Any] | None = None
