"""SQLAlchemy 2.0 ORM models for public schema tables."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Ticker(Base):
    __tablename__ = "tickers"
    __table_args__ = {"schema": "public"}

    ticker: Mapped[str] = mapped_column(String(12), primary_key=True)
    company_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    sector: Mapped[str] = mapped_column(String(100), default="General", nullable=False)
    board: Mapped[str] = mapped_column(String(40), default="Utama", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_lq45: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    track_orderbook: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    track_running_trade: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BrokerCode(Base):
    __tablename__ = "broker_codes"
    __table_args__ = {"schema": "public"}

    broker_code: Mapped[str] = mapped_column(String(6), primary_key=True)
    broker_name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(20), default="Local", nullable=False)


class BrokerSummaryMeta(Base):
    __tablename__ = "broker_summary_meta"
    __table_args__ = (
        UniqueConstraint(
            "ticker", "trade_date", "market_type", "investor_type", name="uq_broksum_meta"
        ),
        {"schema": "public"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(
        String(12), ForeignKey("public.tickers.ticker", ondelete="CASCADE"), nullable=False
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    market_type: Mapped[str] = mapped_column(String(8), default="RG", nullable=False)
    investor_type: Mapped[str] = mapped_column(String(12), default="ALL", nullable=False)
    bandar_action: Mapped[str] = mapped_column(String(30), default="Neutral", nullable=False)
    bandar_score: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=0, nullable=False)
    top1_net_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=0, nullable=False)
    top3_net_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=0, nullable=False)
    top5_net_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=0, nullable=False)
    total_buy_lot: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_buy_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=0, nullable=False)
    total_sell_lot: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_sell_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=0, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BrokerSummaryDaily(Base):
    __tablename__ = "broker_summary_daily"
    __table_args__ = (
        UniqueConstraint(
            "ticker",
            "trade_date",
            "market_type",
            "investor_type",
            "broker_code",
            name="uq_broksum_daily",
        ),
        {"schema": "public"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(
        String(12), ForeignKey("public.tickers.ticker", ondelete="CASCADE"), nullable=False
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    market_type: Mapped[str] = mapped_column(String(8), default="RG", nullable=False)
    investor_type: Mapped[str] = mapped_column(String(12), default="ALL", nullable=False)
    broker_code: Mapped[str] = mapped_column(String(6), nullable=False)
    buy_lot: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    buy_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=0, nullable=False)
    buy_freq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    buy_avg: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    sell_lot: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    sell_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), default=0, nullable=False)
    sell_freq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sell_avg: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=0, nullable=False)
    net_lot: Mapped[int] = mapped_column(
        BigInteger, Computed("buy_lot - sell_lot", persisted=True)
    )
    net_val: Mapped[Decimal] = mapped_column(
        Numeric(20, 2), Computed("buy_val - sell_val", persisted=True)
    )
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class JobRun(Base):
    __tablename__ = "job_runs"
    __table_args__ = {"schema": "public"}

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    job_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="RUNNING", nullable=False)
    triggered_by: Mapped[str] = mapped_column(String(30), default="MANUAL", nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    total_tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    success_tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    empty_tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_tasks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JobTaskLog(Base):
    __tablename__ = "job_task_logs"
    __table_args__ = (
        UniqueConstraint(
            "job_run_id", "ticker", "target_date", name="uq_job_task_ticker_date"
        ),
        {"schema": "public"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("public.job_runs.id", ondelete="CASCADE"), nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(12), nullable=False)
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    attempt_count: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    rows_saved: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SystemSetting(Base):
    __tablename__ = "system_settings"
    __table_args__ = {"schema": "public"}

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = {"schema": "public"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    account_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    token_preview: Mapped[str] = mapped_column(String(40), nullable=False)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class RunningTrade(Base):
    __tablename__ = "running_trades"
    __table_args__ = {"schema": "public"}

    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    ticker: Mapped[str] = mapped_column(String(12), primary_key=True)
    trade_number: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stockbit_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    lot: Mapped[int] = mapped_column(BigInteger, nullable=False)
    trade_val: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    side: Mapped[str] = mapped_column(String(10), nullable=False)
    change_pct: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=0, nullable=False)
    market_type: Mapped[str] = mapped_column(String(8), default="RG", nullable=False)
    buyer_broker: Mapped[str | None] = mapped_column(String(6), nullable=True)
    seller_broker: Mapped[str | None] = mapped_column(String(6), nullable=True)
    buyer_type: Mapped[str | None] = mapped_column(String(12), nullable=True)
    seller_type: Mapped[str | None] = mapped_column(String(12), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
