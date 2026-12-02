"""Unit tests for JWT decoding, trading days calendar, Broksum normalization, Orderbook depth slicing, and SQL safety."""

from __future__ import annotations

import base64
import json
import time
from datetime import date

import pytest

from app.auth.jwt_manager import inspect_token_metadata
from app.collectors.stockbit_client import (
    generate_simulated_broksum,
    generate_simulated_orderbook,
    generate_simulated_running_trade,
    get_previous_trading_days,
    normalize_broksum_payload,
    normalize_orderbook_payload,
    normalize_running_trade_payload,
)
from app.database import (
    orderbook_qualified_table,
    running_trade_partition_name,
    sanitize_ticker,
)


def _make_fake_jwt(exp_offset_sec: int = 3600, email: str = "researcher@univ.ac.id") -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps(
            {
                "sub": "12345",
                "email": email,
                "iat": int(time.time()) - 60,
                "exp": int(time.time()) + exp_offset_sec,
            }
        ).encode()
    ).decode().rstrip("=")
    return f"{header}.{payload}.signature_part"


def test_jwt_metadata_inspection() -> None:
    valid_jwt = _make_fake_jwt(3600, "student@kampus.ac.id")
    meta = inspect_token_metadata(f"Bearer {valid_jwt}")
    assert meta["is_valid"] is True
    assert meta["is_expired"] is False
    assert meta["account_label"] == "student@kampus.ac.id"
    assert meta["remaining_seconds"] > 3500

    expired_jwt = _make_fake_jwt(-120)
    exp_meta = inspect_token_metadata(expired_jwt)
    assert exp_meta["is_valid"] is False
    assert exp_meta["is_expired"] is True


def test_trading_days_excludes_weekends_and_holidays() -> None:
    # 2026-12-01 is Tuesday; 5 trading days back should contain no Saturday (5) or Sunday (6)
    days = get_previous_trading_days(10, anchor=date(2026, 12, 1))
    assert len(days) == 10
    assert days[-1] == date(2026, 12, 1)
    assert all(d.weekday() < 5 for d in days)
    assert days == sorted(days)


def test_broksum_normalization_merges_buy_and_sell() -> None:
    raw = generate_simulated_broksum("BBCA", date(2026, 11, 30), "ALL")
    parsed = normalize_broksum_payload(raw)
    assert parsed["is_empty"] is False
    assert len(parsed["brokers"]) > 0
    assert parsed["meta"]["total_buy_val"] > 0
    assert parsed["meta"]["bandar_action"] in {"Big Acc", "Acc", "Neutral", "Dist", "Big Dist"}


@pytest.mark.parametrize("depth", [4, 5, 6])
def test_orderbook_dynamic_max_levels_slicing(depth: int) -> None:
    raw = generate_simulated_orderbook("BMRI")
    assert len(raw["data"]["bid"]) == 10
    normalized = normalize_orderbook_payload(raw, max_levels=depth)
    assert normalized["depth_captured"] == depth
    assert len(normalized["levels"]) == depth
    assert normalized["levels"][0]["level"] == 1
    assert normalized["levels"][-1]["level"] == depth
    assert normalized["levels"][0]["bid_price"] < normalized["levels"][0]["ask_price"]


def test_sanitize_ticker_and_orderbook_table_naming() -> None:
    assert sanitize_ticker(" bbca ") == "BBCA"
    assert orderbook_qualified_table("BBCA") == "orderbook.ob_bbca"
    with pytest.raises(ValueError):
        sanitize_ticker("BBCA; DROP TABLE tickers;--")


def test_running_trade_normalization_wib_to_wita_and_simulation() -> None:
    raw_payload = {
        "data": {
            "is_open_market": True,
            "running_trade": [
                {
                    "id": "5174009307",
                    "time": "09:42:39",
                    "action": "buy",
                    "code": "KLBF",
                    "price": "1,805",
                    "change": "+1.26%",
                    "lot": "1,250",
                    "buyer": "AK",
                    "seller": "YP",
                    "trade_number": "408,115",
                    "buyer_type": "BROKER_TYPE_FOREIGN",
                    "seller_type": "BROKER_TYPE_LOCAL",
                    "market_board": "RG",
                    "value": {"raw": 225625000, "formatted": "225.6M"},
                }
            ],
        }
    }
    parsed = normalize_running_trade_payload(raw_payload, anchor_wib_date=date(2026, 12, 2))
    assert parsed["is_open_market"] is True
    assert len(parsed["trades"]) == 1
    tr = parsed["trades"][0]
    assert tr["ticker"] == "KLBF"
    assert tr["price"] == 1805
    assert tr["lot"] == 1250
    assert tr["trade_number"] == 408115
    assert tr["side"] == "BUY"
    assert float(tr["trade_val"]) == 225625000.0
    assert float(tr["change_pct"]) == 1.26
    assert tr["buyer_broker"] == "AK"
    assert tr["seller_broker"] == "YP"
    assert tr["buyer_type"] == "FOREIGN"
    # 09:42:39 WIB (+07:00) -> 10:42:39 WITA (+08:00)
    assert tr["executed_at"].hour == 10
    assert tr["executed_at"].minute == 42

    sim1 = generate_simulated_running_trade(["BBCA", "BMRI"], count=10, min_lot=50)
    sim2 = generate_simulated_running_trade(["BBCA", "BMRI"], count=10, min_lot=50)
    p1 = normalize_running_trade_payload(sim1)
    p2 = normalize_running_trade_payload(sim2)
    assert len(p1["trades"]) == 10
    assert all(t["lot"] >= 50 for t in p1["trades"])
    assert max(t["trade_number"] for t in p2["trades"]) > max(
        t["trade_number"] for t in p1["trades"]
    )


def test_running_trade_partition_naming() -> None:
    assert running_trade_partition_name(date(2026, 12, 2)) == "public.running_trades_20261202"


def test_fastapi_routes_registered() -> None:
    from app.main import app

    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/api/health" in openapi_paths
    assert "/api/overview" in openapi_paths
    assert "/api/broksum/summary" in openapi_paths
    assert "/api/orderbook/status" in openapi_paths
    assert "/api/orderbook/truncate/{ticker}" in openapi_paths
    assert "/api/running-trade/status" in openapi_paths
    assert "/api/running-trade/control" in openapi_paths
    assert "/api/running-trade/recent" in openapi_paths
    assert "/api/running-trade/analytics" in openapi_paths
    assert "/api/running-trade/truncate" in openapi_paths
    assert "/api/jobs/broksum/historical" in openapi_paths
    assert "/api/jobs/broksum/eod" in openapi_paths
    assert "/api/auth/token" in openapi_paths
    assert "/api/settings" in openapi_paths
