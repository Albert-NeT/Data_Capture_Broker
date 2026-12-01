"""Authentication & JWT Session API endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.jwt_manager import (
    get_jwt_status,
    request_playwright_refresh,
    store_jwt_token,
)
from app.database import get_db
from app.models import AuthSession
from app.schemas import ManualJwtRequest

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.get("/status")
async def read_auth_status(session: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    status = await get_jwt_status()
    history_rows = (
        await session.scalars(select(AuthSession).order_by(AuthSession.created_at.desc()).limit(15))
    ).all()
    return {
        "current": status,
        "history": [
            {
                "id": r.id,
                "source": r.source,
                "account_label": r.account_label,
                "token_preview": r.token_preview,
                "issued_at": r.issued_at.isoformat() if r.issued_at else None,
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "is_valid": r.is_valid,
                "created_at": r.created_at.isoformat(),
            }
            for r in history_rows
        ],
    }


@router.post("/token")
async def submit_manual_jwt(
    req: ManualJwtRequest,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        meta = await store_jwt_token(
            session=session,
            raw_token=req.token,
            source="MANUAL_UI",
            account_override=req.account_label,
        )
        return {"ok": True, "message": "Token JWT berhasil divalidasi dan disimpan.", "meta": meta}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/refresh")
async def trigger_auto_refresh() -> dict[str, Any]:
    await request_playwright_refresh()
    return {
        "ok": True,
        "message": "Permintaan refresh token dikirim ke container Playwright auth-service.",
    }
