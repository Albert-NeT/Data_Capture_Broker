"""Async HTTP/2 Stockbit API client, rate-limit handler, payload normalizers, and trading calendar utilities."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.auth.jwt_manager import get_active_jwt, request_playwright_refresh
from app.config import settings
from app.redis_client import acquire_rate_limit_slot, publish_event


class StockbitAuthError(Exception):
    """Raised when JWT token is missing or rejected (HTTP 401/403)."""


class StockbitRateLimitError(Exception):
    """Raised on HTTP 429 or transient 5xx so tenacity backs off cleanly."""


MARKET_BOARD_MAP = {
    "RG": "MARKET_BOARD_REGULER",
    "TN": "MARKET_BOARD_TUNAI",
    "NG": "MARKET_BOARD_NEGO",
}

INVESTOR_TYPE_MAP = {
    "ALL": "INVESTOR_TYPE_ALL",
    "FOREIGN": "INVESTOR_TYPE_FOREIGN",
    "DOMESTIC": "INVESTOR_TYPE_DOMESTIC",
}

# Known IDX National Holidays (extensible)
IDX_HOLIDAYS: set[date] = {
    date(2026, 1, 1),
    date(2026, 3, 19),
    date(2026, 3, 20),
    date(2026, 4, 3),
    date(2026, 5, 1),
    date(2026, 5, 14),
    date(2026, 6, 1),
    date(2026, 8, 17),
    date(2026, 12, 25),
}


def get_previous_trading_days(days: int, anchor: date | None = None) -> list[date]:
    """Return `days` valid IDX trading days (Monday-Friday excluding holidays), oldest to newest."""
    cursor = anchor or date.today()
    result: list[date] = []
    while len(result) < days:
        if cursor.weekday() < 5 and cursor not in IDX_HOLIDAYS:
            result.append(cursor)
        cursor -= timedelta(days=1)
    result.reverse()
    return result


def _to_int(val: Any) -> int:
    if val is None or val == "":
        return 0
    if isinstance(val, (int, float, Decimal)):
        return int(round(float(val)))
    cleaned = str(val).replace(",", "").strip()
    try:
        return int(round(float(cleaned)))
    except ValueError:
        return 0


def _to_decimal(val: Any) -> Decimal:
    if val is None or val == "":
        return Decimal("0")
    if isinstance(val, Decimal):
        return val
    cleaned = str(val).replace(",", "").strip()
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except Exception:
        return Decimal("0")


def normalize_broksum_payload(raw_json: dict[str, Any]) -> dict[str, Any]:
    """
    Normalize Stockbit `/marketdetectors/{ticker}` response into unified broker rows + meta summary.
    Merges `brokers_buy` and `brokers_sell` per `broker_code` so both Gross and Net are exact.
    """
    data = raw_json.get("data") if isinstance(raw_json, dict) else None
    if not isinstance(data, dict):
        return {"is_empty": True, "meta": {}, "brokers": []}

    bs = data.get("broker_summary") or data
    bandar = data.get("bandar_detector") or {}

    buyers = bs.get("brokers_buy") or bs.get("buy") or []
    sellers = bs.get("brokers_sell") or bs.get("sell") or []

    merged: dict[str, dict[str, Any]] = {}

    for item in buyers:
        code = str(item.get("netbs_broker_code") or item.get("broker_code") or item.get("code") or "").strip().upper()
        if not code:
            continue
        lot = _to_int(item.get("blot") or item.get("blotv") or item.get("buy_lot") or item.get("lot"))
        val = _to_decimal(item.get("bval") or item.get("bvalv") or item.get("buy_val") or item.get("val"))
        freq = _to_int(item.get("bfreq") or item.get("buy_freq") or item.get("freq"))
        avg = _to_decimal(item.get("netbs_buy_avg_price") or item.get("bavg") or item.get("buy_avg") or (val / (lot * 100) if lot > 0 else 0))
        merged[code] = {
            "broker_code": code,
            "buy_lot": lot,
            "buy_val": val,
            "buy_freq": freq,
            "buy_avg": avg,
            "sell_lot": 0,
            "sell_val": Decimal("0"),
            "sell_freq": 0,
            "sell_avg": Decimal("0"),
        }

    for item in sellers:
        code = str(item.get("netbs_broker_code") or item.get("broker_code") or item.get("code") or "").strip().upper()
        if not code:
            continue
        # Sell values in Stockbit sometimes carry a negative sign; store absolute sell side cleanly
        lot = abs(_to_int(item.get("slot") or item.get("slotv") or item.get("sell_lot") or item.get("lot")))
        val = abs(_to_decimal(item.get("sval") or item.get("svalv") or item.get("sell_val") or item.get("val")))
        freq = abs(_to_int(item.get("sfreq") or item.get("sell_freq") or item.get("freq")))
        avg = abs(_to_decimal(item.get("netbs_sell_avg_price") or item.get("savg") or item.get("sell_avg") or (val / (lot * 100) if lot > 0 else 0)))
        if code not in merged:
            merged[code] = {
                "broker_code": code,
                "buy_lot": 0,
                "buy_val": Decimal("0"),
                "buy_freq": 0,
                "buy_avg": Decimal("0"),
                "sell_lot": lot,
                "sell_val": val,
                "sell_freq": freq,
                "sell_avg": avg,
            }
        else:
            merged[code]["sell_lot"] = lot
            merged[code]["sell_val"] = val
            merged[code]["sell_freq"] = freq
            merged[code]["sell_avg"] = avg

    brokers_list = list(merged.values())
    if not brokers_list:
        return {"is_empty": True, "meta": {}, "brokers": []}

    # Compute meta summary & Bandar Action if not explicitly provided
    total_buy_lot = sum(b["buy_lot"] for b in brokers_list)
    total_buy_val = sum((b["buy_val"] for b in brokers_list), Decimal("0"))
    total_sell_lot = sum(b["sell_lot"] for b in brokers_list)
    total_sell_val = sum((b["sell_val"] for b in brokers_list), Decimal("0"))

    sorted_by_net = sorted(brokers_list, key=lambda x: x["buy_val"] - x["sell_val"], reverse=True)
    nets = [b["buy_val"] - b["sell_val"] for b in sorted_by_net]
    top1_net = nets[0] if nets else Decimal("0")
    top3_net = sum(nets[:3], Decimal("0"))
    top5_net = sum(nets[:5], Decimal("0"))

    raw_action = (
        bandar.get("broker_accdist")
        or bandar.get("accdist")
        or bs.get("bandar_action")
        or ""
    )
    if not raw_action:
        denom = max(total_buy_val, Decimal("1"))
        ratio = float(top3_net / denom) * 100.0
        if ratio >= 20:
            raw_action = "Big Acc"
        elif ratio >= 6:
            raw_action = "Acc"
        elif ratio <= -20:
            raw_action = "Big Dist"
        elif ratio <= -6:
            raw_action = "Dist"
        else:
            raw_action = "Neutral"
    else:
        ratio = float(top3_net / max(total_buy_val, Decimal("1"))) * 100.0

    score = max(-100.0, min(100.0, round(ratio * 2.5, 2)))

    return {
        "is_empty": False,
        "meta": {
            "bandar_action": str(raw_action),
            "bandar_score": Decimal(str(score)),
            "top1_net_val": top1_net,
            "top3_net_val": top3_net,
            "top5_net_val": top5_net,
            "total_buy_lot": total_buy_lot,
            "total_buy_val": total_buy_val,
            "total_sell_lot": total_sell_lot,
            "total_sell_val": total_sell_val,
        },
        "brokers": brokers_list,
    }


def normalize_orderbook_payload(raw_json: dict[str, Any], max_levels: int = 5) -> dict[str, Any]:
    """
    Normalize Stockbit Orderbook JSON and slice Bid/Ask strictly to `max_levels` rows
    (default 5 rows per professor's 4-6 rows instruction, configurable 1-12).
    """
    max_levels = max(1, min(12, int(max_levels)))
    data = raw_json.get("data") if isinstance(raw_json, dict) else raw_json
    if not isinstance(data, dict):
        raise ValueError("Payload Orderbook kosong atau tidak valid.")

    bids_raw = data.get("bid") or data.get("bids") or []
    asks_raw = data.get("offer") or data.get("ask") or data.get("asks") or []

    depth = min(max_levels, max(len(bids_raw), len(asks_raw)))
    levels: list[dict[str, Any]] = []
    for idx in range(depth):
        b = bids_raw[idx] if idx < len(bids_raw) else {}
        a = asks_raw[idx] if idx < len(asks_raw) else {}
        # Stockbit sometimes reports volume in shares (1 lot = 100 shares) or directly in lots
        b_vol = _to_int(b.get("lot") if "lot" in b else _to_int(b.get("volume", 0)) // 100 if "volume" in b else 0)
        a_vol = _to_int(a.get("lot") if "lot" in a else _to_int(a.get("volume", 0)) // 100 if "volume" in a else 0)
        levels.append(
            {
                "level": idx + 1,
                "bid_price": _to_int(b.get("price")),
                "bid_lot": b_vol,
                "bid_freq": _to_int(b.get("que_num") or b.get("freq") or b.get("frequency")),
                "ask_price": _to_int(a.get("price")),
                "ask_lot": a_vol,
                "ask_freq": _to_int(a.get("que_num") or a.get("freq") or a.get("frequency")),
            }
        )

    total_bid_info = data.get("total_bid_offer") or {}
    bid_summary = total_bid_info.get("bid") or {}
    ask_summary = total_bid_info.get("offer") or {}

    # Note: Stockbit `total_bid_offer.bid.raw_lot` / `lot` is reported in shares (1 lot = 100 shares)
    raw_bid_shares = _to_int(bid_summary.get("raw_lot") or bid_summary.get("lot"))
    raw_ask_shares = _to_int(ask_summary.get("raw_lot") or ask_summary.get("lot"))

    total_bid_lot = _to_int(data.get("total_bid_lot")) or (
        raw_bid_shares // 100 if raw_bid_shares > 0 else sum(lv["bid_lot"] for lv in levels)
    )
    total_ask_lot = _to_int(data.get("total_ask_lot")) or (
        raw_ask_shares // 100 if raw_ask_shares > 0 else sum(lv["ask_lot"] for lv in levels)
    )

    total_bid_freq = _to_int(
        data.get("total_bid_freq")
        or bid_summary.get("raw_freq")
        or bid_summary.get("freq")
        or bid_summary.get("que_num")
    ) or sum(lv["bid_freq"] for lv in levels)

    total_ask_freq = _to_int(
        data.get("total_ask_freq")
        or ask_summary.get("raw_freq")
        or ask_summary.get("freq")
        or ask_summary.get("que_num")
    ) or sum(lv["ask_freq"] for lv in levels)

    ara_field = data.get("ara")
    arb_field = data.get("arb")
    ara_val = _to_int(ara_field.get("value") if isinstance(ara_field, dict) else ara_field)
    arb_val = _to_int(arb_field.get("value") if isinstance(arb_field, dict) else arb_field)

    canonical_levels = json.dumps(levels, sort_keys=True)
    snap_hash = hashlib.md5(canonical_levels.encode("utf-8")).hexdigest()

    return {
        "snapshot_hash": snap_hash,
        "open_price": _to_int(data.get("open")),
        "high_price": _to_int(data.get("high")),
        "low_price": _to_int(data.get("low")),
        "prev_price": _to_int(data.get("previous") or data.get("prev")),
        "last_price": _to_int(data.get("close") or data.get("lastprice") or data.get("last")),
        "ara_price": ara_val,
        "arb_price": arb_val,
        "total_lot": _to_int(data.get("lot") if "lot" in data else _to_int(data.get("volume", 0)) // 100),
        "total_val": _to_decimal(data.get("value") or data.get("val")),
        "avg_price": _to_decimal(data.get("average") or data.get("avg")),
        "total_bid_lot": total_bid_lot,
        "total_bid_freq": total_bid_freq,
        "total_ask_lot": total_ask_lot,
        "total_ask_freq": total_ask_freq,
        "depth_captured": len(levels),
        "levels": levels,
    }


def generate_simulated_broksum(ticker: str, trade_date: date, investor_type: str = "ALL") -> dict[str, Any]:
    """Opt-in realistic simulation payload for testing/demo when live Stockbit JWT is not set."""
    rng = random.Random(f"{ticker}:{trade_date.isoformat()}:{investor_type}")
    base_price = rng.choice([212, 980, 1450, 3850, 5200, 9650])
    broker_pool = ["AK", "CC", "BK", "AZ", "NI", "ZP", "RO", "YB", "XA", "YP", "MG", "XL", "PD", "BQ"]
    selected = rng.sample(broker_pool, k=10)
    buyers = []
    sellers = []
    for idx, code in enumerate(selected):
        b_lot = rng.randint(2_000, 350_000) if idx < 7 else rng.randint(0, 15_000)
        s_lot = rng.randint(2_000, 300_000) if idx >= 3 else rng.randint(0, 20_000)
        b_avg = round(base_price * rng.uniform(0.985, 1.015), 0)
        s_avg = round(base_price * rng.uniform(0.985, 1.015), 0)
        if b_lot > 0:
            buyers.append(
                {
                    "netbs_broker_code": code,
                    "blot": b_lot,
                    "bval": b_lot * 100 * b_avg,
                    "bfreq": max(5, b_lot // rng.randint(40, 200)),
                    "netbs_buy_avg_price": b_avg,
                }
            )
        if s_lot > 0:
            sellers.append(
                {
                    "netbs_broker_code": code,
                    "slot": s_lot,
                    "sval": s_lot * 100 * s_avg,
                    "sfreq": max(5, s_lot // rng.randint(40, 200)),
                    "netbs_sell_avg_price": s_avg,
                }
            )
    return {"data": {"broker_summary": {"brokers_buy": buyers, "brokers_sell": sellers}}}


def generate_simulated_orderbook(ticker: str) -> dict[str, Any]:
    """Opt-in realistic IDX tick-size orderbook snapshot for offline demo/testing."""
    seed_val = sum(ord(c) for c in ticker)
    rng = random.Random()
    prev = 200 + (seed_val % 40) * 50
    tick = 2 if prev < 500 else (5 if prev < 2000 else (10 if prev < 5000 else 25))
    mid = prev + rng.choice([-2, -1, 0, 1, 2, 3]) * tick
    bids = []
    asks = []
    for i in range(10):
        bids.append(
            {
                "price": mid - i * tick,
                "lot": rng.randint(8_000, 75_000),
                "que_num": rng.randint(40, 420),
            }
        )
        asks.append(
            {
                "price": mid + (i + 1) * tick,
                "lot": rng.randint(8_000, 75_000),
                "que_num": rng.randint(40, 420),
            }
        )
    tot_lot = rng.randint(900_000, 4_500_000)
    return {
        "data": {
            "open": prev + tick,
            "high": mid + 4 * tick,
            "low": prev - 2 * tick,
            "previous": prev,
            "close": mid,
            "ara": int(round(prev * 1.25 / tick) * tick),
            "arb": int(round(prev * 0.75 / tick) * tick),
            "lot": tot_lot,
            "value": tot_lot * 100 * mid,
            "average": mid,
            "bid": bids,
            "offer": asks,
        }
    }


class StockbitClient:
    """Shared async HTTP/2 client with rate-limiting and retry resilience."""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=settings.stockbit.base_api_url,
                http2=True,
                timeout=httpx.Timeout(settings.stockbit.request_timeout_sec),
                limits=httpx.Limits(max_connections=60, max_keepalive_connections=30),
                headers={
                    "Accept": "application/json, text/plain, */*",
                    "Origin": "https://stockbit.com",
                    "Referer": "https://stockbit.com/",
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    ),
                },
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    @retry(
        retry=retry_if_exception_type((StockbitRateLimitError, httpx.TransportError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1.2, min=1, max=12),
        reraise=True,
    )
    async def _request_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        jwt_token = await get_active_jwt()
        if not jwt_token:
            raise StockbitAuthError(
                "Token JWT Stockbit belum aktif atau sudah kedaluwarsa. Silakan masukkan/refresh JWT di menu Auth & Settings."
            )

        await acquire_rate_limit_slot()
        client = await self._get_client()
        resp = await client.get(
            path,
            params=params,
            headers={"Authorization": f"Bearer {jwt_token}"},
        )

        if resp.status_code in (401, 403):
            await request_playwright_refresh()
            raise StockbitAuthError(f"Stockbit menolak sesi JWT (HTTP {resp.status_code}).")

        if resp.status_code == 429 or resp.status_code >= 500:
            await publish_event(
                "RATE_LIMIT_BACKOFF",
                f"Stockbit mengembalikan HTTP {resp.status_code} pada {path}; melakukan exponential backoff...",
                level="warning",
            )
            raise StockbitRateLimitError(f"HTTP {resp.status_code} pada {path}")

        resp.raise_for_status()
        return resp.json()

    async def fetch_broksum(
        self,
        ticker: str,
        trade_date: date,
        market_type: str = "RG",
        investor_type: str = "ALL",
        allow_simulation: bool = False,
    ) -> dict[str, Any]:
        date_str = trade_date.isoformat()
        params = {
            "from": date_str,
            "to": date_str,
            "transaction_type": "TRANSACTION_TYPE_NET",
            "market_board": MARKET_BOARD_MAP.get(market_type, "MARKET_BOARD_REGULER"),
            "investor_type": INVESTOR_TYPE_MAP.get(investor_type, "INVESTOR_TYPE_ALL"),
            "limit": 100,
        }
        try:
            raw = await self._request_json(f"/marketdetectors/{ticker.upper()}", params=params)
        except StockbitAuthError:
            if allow_simulation:
                raw = generate_simulated_broksum(ticker.upper(), trade_date, investor_type)
            else:
                raise
        return normalize_broksum_payload(raw)

    async def fetch_orderbook(
        self,
        ticker: str,
        max_levels: int | None = None,
        allow_simulation: bool = False,
    ) -> dict[str, Any]:
        levels_limit = max_levels or settings.orderbook.max_levels
        try:
            raw = await self._request_json(
                f"/company-price-feed/v2/orderbook/companies/{ticker.upper()}"
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raw = await self._request_json(f"/orderbook/companies/{ticker.upper()}")
            else:
                raise
        except StockbitAuthError:
            if allow_simulation:
                raw = generate_simulated_orderbook(ticker.upper())
            else:
                raise
        return normalize_orderbook_payload(raw, max_levels=levels_limit)

    async def fetch_all_idx_tickers(self) -> list[dict[str, Any]]:
        """Fetch full ~900+ IDX stock universe from Stockbit company list API."""
        endpoints = [
            "/emitten/company-list",
            "/findata-view/company/list",
        ]
        for ep in endpoints:
            try:
                raw = await self._request_json(ep)
                items = raw.get("data") if isinstance(raw, dict) else raw
                if isinstance(items, dict):
                    items = items.get("companies") or items.get("list") or []
                if isinstance(items, list) and len(items) > 50:
                    parsed: list[dict[str, Any]] = []
                    for it in items:
                        code = str(it.get("symbol") or it.get("code") or it.get("ticker") or "").strip().upper()
                        # Keep regular 4-letter IDX equity tickers
                        if len(code) == 4 and code.isalpha():
                            parsed.append(
                                {
                                    "ticker": code,
                                    "company_name": str(it.get("name") or it.get("company_name") or code)[:200],
                                    "sector": str(it.get("sector") or it.get("sub_sector") or "IDX Equity")[:100],
                                    "board": str(it.get("board") or "Utama")[:40],
                                }
                            )
                    if parsed:
                        return parsed
            except Exception:
                continue
        return []


stockbit_client = StockbitClient()
