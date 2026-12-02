"""Centralized configuration loader syncing config.yaml, environment variables, and DB settings."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


def _find_config_path() -> Path:
    env_path = os.getenv("APP_CONFIG_PATH")
    if env_path and Path(env_path).exists():
        return Path(env_path)
    candidates = [
        Path("/app/config/config.yaml"),
        Path(__file__).resolve().parents[2] / "config" / "config.yaml",
        Path.cwd() / "config" / "config.yaml",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[1]


class RateLimitConfig(BaseModel):
    max_requests_per_second: int = Field(default=8, ge=1, le=50)
    burst_size: int = Field(default=15, ge=1, le=100)
    max_retries: int = Field(default=3, ge=0, le=10)


class StockbitConfig(BaseModel):
    base_api_url: str = "https://exodus.stockbit.com"
    app_web_url: str = "https://stockbit.com"
    request_timeout_sec: float = 15.0
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)


class BroksumConfig(BaseModel):
    default_historical_days: int = Field(default=30, ge=1, le=365)
    eod_cron_wita: str = "30 18 * * 1-5"
    readiness_probe_tickers: list[str] = Field(
        default_factory=lambda: ["BBCA", "BBRI", "BMRI", "TLKM", "ASII"]
    )
    readiness_retry_minutes: int = Field(default=10, ge=1, le=60)
    readiness_max_hour_wita: int = Field(default=21, ge=18, le=23)
    market_types: list[str] = Field(default_factory=lambda: ["RG"])
    investor_types: list[str] = Field(default_factory=lambda: ["ALL", "FOREIGN", "DOMESTIC"])
    retention_mode: str = "permanent"  # "permanent" | "staging_manual_truncate"


class OrderbookSessionsWita(BaseModel):
    session_1_start: str = "09:55"
    session_1_end: str = "13:02"
    session_2_start: str = "14:28"
    session_2_end: str = "17:16"
    fri_session_1_start: str = "09:55"
    fri_session_1_end: str = "12:32"
    fri_session_2_start: str = "14:58"
    fri_session_2_end: str = "17:16"


class OrderbookConfig(BaseModel):
    max_levels: int = Field(default=5, ge=1, le=12)
    poll_interval_sec: float = Field(default=2.0, ge=0.5, le=60.0)
    deduplicate_unchanged: bool = True
    scope: str = "watchlist"  # "watchlist" | "all_active"
    auto_schedule_enabled: bool = True
    sessions_wita: OrderbookSessionsWita = Field(default_factory=OrderbookSessionsWita)


class RunningTradeConfig(BaseModel):
    poll_interval_sec: float = Field(default=1.0, ge=0.5, le=30.0)
    scope: str = "watchlist"  # "watchlist" | "all_active"
    min_lot: int = Field(default=1, ge=1, le=100000)
    flush_interval_ms: int = Field(default=400, ge=100, le=5000)
    retention_days: int = Field(default=7, ge=1, le=90)
    max_pages_per_cycle: int = Field(default=3, ge=1, le=10)
    max_rps: int = Field(default=4, ge=1, le=20)
    auto_schedule_enabled: bool = True


class WorkersConfig(BaseModel):
    broksum_concurrency: int = Field(default=10, ge=1, le=50)
    orderbook_concurrency: int = Field(default=15, ge=1, le=50)
    db_batch_size: int = Field(default=200, ge=10, le=2000)


class AppConfig(BaseModel):
    timezone: str = "Asia/Makassar"
    stockbit: StockbitConfig = Field(default_factory=StockbitConfig)
    broksum: BroksumConfig = Field(default_factory=BroksumConfig)
    orderbook: OrderbookConfig = Field(default_factory=OrderbookConfig)
    running_trade: RunningTradeConfig = Field(default_factory=RunningTradeConfig)
    workers: WorkersConfig = Field(default_factory=WorkersConfig)

    @property
    def database_url(self) -> str:
        return os.getenv(
            "DATABASE_URL",
            "postgresql+asyncpg://stockbit_user:stockbit_secret_2026@localhost:5432/stockbit_capture",
        )

    @property
    def redis_url(self) -> str:
        return os.getenv("REDIS_URL", "redis://localhost:6379/0")

    @property
    def initial_jwt(self) -> str:
        return os.getenv("STOCKBIT_INITIAL_JWT", "").strip()


def load_config() -> AppConfig:
    cfg_path = _find_config_path()
    raw: dict[str, Any] = {}
    if cfg_path.exists():
        with cfg_path.open("r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh)
            if isinstance(loaded, dict):
                raw = loaded
    return AppConfig.model_validate(raw)


def save_config_yaml(cfg: AppConfig) -> None:
    """Persist updated configuration back to config.yaml when writable."""
    cfg_path = _find_config_path()
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        with cfg_path.open("w", encoding="utf-8") as fh:
            yaml.safe_dump(cfg.model_dump(), fh, sort_keys=False, allow_unicode=True)
    except OSError:
        # Container mount might be read-only; DB + Redis still keep runtime settings synced
        pass


def reload_runtime_config_from_dict(raw: dict[str, Any]) -> None:
    """Validate runtime config dict and apply updates in-place on global `settings`."""
    restored = AppConfig.model_validate(raw)
    settings.broksum = restored.broksum
    settings.orderbook = restored.orderbook
    settings.running_trade = restored.running_trade
    settings.workers = restored.workers
    settings.stockbit = restored.stockbit


settings = load_config()
