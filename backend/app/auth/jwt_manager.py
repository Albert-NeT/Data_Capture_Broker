"""JWT Bearer Token decoder, validator, Redis cache store, and PostgreSQL audit logger."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import AuthSession
from app.redis_client import get_redis, publish_event

REDIS_JWT_KEY = "stockbit:auth:jwt"
REDIS_JWT_META_KEY = "stockbit:auth:meta"
REFRESH_TRIGGER_CHANNEL = "stockbit:auth:refresh_request"


def clean_bearer_token(raw_token: str) -> str:
    token = raw_token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def decode_jwt_unverified(token: str) -> dict[str, Any]:
    """Decode JWT payload claims (`exp`, `iat`, `sub`, `email`, `username`) without secret key."""
    cleaned = clean_bearer_token(token)
    parts = cleaned.split(".")
    if len(parts) < 2:
        raise ValueError("Format JWT tidak valid (harus terdiri dari header.payload.signature).")
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded_bytes = base64.urlsafe_b64decode(payload_b64 + padding)
        claims = json.loads(decoded_bytes.decode("utf-8"))
        if not isinstance(claims, dict):
            raise ValueError("Payload JWT bukan objek JSON.")
        return claims
    except Exception as exc:
        raise ValueError(f"Gagal membaca payload JWT: {exc}") from exc


def inspect_token_metadata(token: str) -> dict[str, Any]:
    cleaned = clean_bearer_token(token)
    if len(cleaned) < 24 or " " in cleaned:
        raise ValueError("Format Bearer Token Stockbit tidak valid atau terlalu pendek.")

    now = datetime.now(timezone.utc)
    preview = f"{cleaned[:12]}...{cleaned[-8:]}" if len(cleaned) > 24 else cleaned[:12]

    # Case 1: Standard 3-segment JWT (eyJ...)
    if cleaned.count(".") == 2 and cleaned.startswith("eyJ"):
        claims = decode_jwt_unverified(cleaned)
        exp_ts = claims.get("exp")
        iat_ts = claims.get("iat")
        expires_at = (
            datetime.fromtimestamp(exp_ts, tz=timezone.utc)
            if isinstance(exp_ts, (int, float))
            else None
        )
        issued_at = (
            datetime.fromtimestamp(iat_ts, tz=timezone.utc)
            if isinstance(iat_ts, (int, float))
            else None
        )
        remaining_sec = int((expires_at - now).total_seconds()) if expires_at else None
        is_expired = remaining_sec is not None and remaining_sec <= 0
        nested = claims.get("data") if isinstance(claims.get("data"), dict) else {}
        account = (
            claims.get("email")
            or claims.get("username")
            or claims.get("user")
            or claims.get("sub")
            or nested.get("ema")
            or nested.get("use")
            or nested.get("ful")
            or nested.get("uid")
            or "Stockbit User"
        )
        return {
            "token_preview": preview,
            "account_label": str(account),
            "issued_at": issued_at.isoformat() if issued_at else None,
            "expires_at": expires_at.isoformat() if expires_at else None,
            "remaining_seconds": remaining_sec,
            "is_expired": is_expired,
            "is_valid": not is_expired,
        }

    # Case 2: Encrypted / Opaque Stockbit Session Bearer Token
    from datetime import timedelta

    expires_at = now + timedelta(hours=12)
    return {
        "token_preview": preview,
        "account_label": "Stockbit Encrypted Session",
        "issued_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "remaining_seconds": 12 * 3600,
        "is_expired": False,
        "is_valid": True,
    }


async def store_jwt_token(
    session: AsyncSession,
    raw_token: str,
    source: str = "MANUAL_UI",
    account_override: str | None = None,
) -> dict[str, Any]:
    cleaned = clean_bearer_token(raw_token)
    meta = inspect_token_metadata(cleaned)
    if account_override:
        meta["account_label"] = account_override
    meta["source"] = source
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()

    r = get_redis()
    await r.set(REDIS_JWT_KEY, cleaned)
    await r.set(REDIS_JWT_META_KEY, json.dumps(meta))

    # Invalidate older sessions in audit log & insert new record
    await session.execute(update(AuthSession).values(is_valid=False))
    issued_dt = datetime.fromisoformat(meta["issued_at"]) if meta["issued_at"] else None
    expires_dt = datetime.fromisoformat(meta["expires_at"]) if meta["expires_at"] else None

    audit = AuthSession(
        source=source,
        account_label=meta["account_label"],
        token_preview=meta["token_preview"],
        issued_at=issued_dt,
        expires_at=expires_dt,
        is_valid=bool(meta["is_valid"]),
    )
    session.add(audit)
    await session.commit()

    await publish_event(
        "AUTH_UPDATED",
        f"Token JWT Stockbit diperbarui melalui {source} ({meta['account_label']})",
        level="success" if meta["is_valid"] else "warning",
        payload=meta,
    )
    return meta


async def get_active_jwt() -> str | None:
    """Return active non-expired JWT token from Redis (or initial env fallback)."""
    r = get_redis()
    token = await r.get(REDIS_JWT_KEY)
    if not token and settings.initial_jwt:
        token = clean_bearer_token(settings.initial_jwt)
    if not token:
        return None
    try:
        meta = inspect_token_metadata(token)
        if meta["is_expired"]:
            return None
        return token
    except ValueError:
        return None


async def get_jwt_status() -> dict[str, Any]:
    r = get_redis()
    token = await r.get(REDIS_JWT_KEY)
    raw_meta = await r.get(REDIS_JWT_META_KEY)
    source = "REDIS"
    if not token and settings.initial_jwt:
        token = clean_bearer_token(settings.initial_jwt)
        source = "ENV_INIT"

    if not token:
        return {
            "configured": False,
            "is_valid": False,
            "is_expired": True,
            "remaining_seconds": 0,
            "source": None,
            "account_label": None,
            "token_preview": None,
            "expires_at": None,
            "needs_refresh": True,
        }

    try:
        live_meta = inspect_token_metadata(token)
        saved_meta = json.loads(raw_meta) if raw_meta else {}
        rem = live_meta["remaining_seconds"]
        return {
            "configured": True,
            "is_valid": live_meta["is_valid"],
            "is_expired": live_meta["is_expired"],
            "remaining_seconds": rem,
            "needs_refresh": rem is not None and rem < 600,  # Refresh 10 minutes before expiry
            "source": saved_meta.get("source", source),
            "account_label": saved_meta.get("account_label") or live_meta["account_label"],
            "token_preview": live_meta["token_preview"],
            "issued_at": live_meta["issued_at"],
            "expires_at": live_meta["expires_at"],
        }
    except ValueError as exc:
        return {
            "configured": True,
            "is_valid": False,
            "is_expired": True,
            "remaining_seconds": 0,
            "needs_refresh": True,
            "error": str(exc),
        }


async def request_playwright_refresh() -> None:
    r = get_redis()
    acquired = await r.set("stockbit:auth:refresh_cooldown", "1", ex=45, nx=True)
    if not acquired:
        return
    await r.publish(REFRESH_TRIGGER_CHANNEL, "refresh")
    await publish_event(
        "AUTH_REFRESH_REQUESTED",
        "Permintaan auto-refresh sesi JWT dikirim ke service Playwright.",
        level="info",
    )
