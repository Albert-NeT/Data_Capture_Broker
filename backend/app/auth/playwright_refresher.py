"""Headless Playwright persistent session service for automatic Stockbit JWT refresh."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from app.auth.jwt_manager import (
    REFRESH_TRIGGER_CHANNEL,
    get_jwt_status,
    store_jwt_token,
)
from app.config import settings
from app.database import AsyncSessionLocal
from app.redis_client import get_redis, publish_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s [AUTH] %(levelname)s: %(message)s")
logger = logging.getLogger("playwright_refresher")

AUTH_STATE_DIR = Path(os.getenv("AUTH_STATE_DIR", "/app/data/auth_state"))
STORAGE_STATE_FILE = AUTH_STATE_DIR / "storage_state.json"


async def capture_jwt_from_saved_session() -> str | None:
    """Open headless Chromium with saved `storage_state.json` and intercept Stockbit Bearer JWT."""
    if not STORAGE_STATE_FILE.exists():
        logger.info("Belum ada storage_state.json di %s; menunggu login awal atau input token UI.", STORAGE_STATE_FILE)
        await publish_event(
            "AUTH_NO_STORAGE_STATE",
            "Profil sesi Playwright belum tersedia. Gunakan menu Paste JWT di UI atau jalankan scripts/login_stockbit.py.",
            level="warning",
        )
        return None

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        logger.warning("Playwright belum terinstal di environment ini.")
        return None

    captured_token: str | None = None

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        context = await browser.new_context(
            storage_state=str(STORAGE_STATE_FILE),
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        page = await context.new_page()

        def _on_request(request) -> None:
            nonlocal captured_token
            if captured_token:
                return
            if "stockbit.com" not in request.url.lower():
                return
            auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
            if auth_header and auth_header.lower().startswith("bearer "):
                cand = auth_header.split(" ", 1)[1].strip()
                if cand.startswith("eyJ") and cand.count(".") == 2 and "/login" not in page.url.lower():
                    captured_token = cand

        page.on("request", _on_request)
        try:
            await page.goto(f"{settings.stockbit.app_web_url}/symbol/BBCA", wait_until="domcontentloaded", timeout=30000)
            for _ in range(16):
                if captured_token:
                    break
                all_cookies = await context.cookies()
                for ck in all_cookies:
                    if ck.get("name") == "sb_social_access_token" and ck.get("value", "").startswith("eyJ"):
                        captured_token = ck["value"].strip()
                        break
                if captured_token:
                    break
                await asyncio.sleep(0.5)

            # Fallback: inspect localStorage keys commonly used by Stockbit web client
            if not captured_token:
                token_candidate = await page.evaluate(
                    """() => {
                        for (let i = 0; i < localStorage.length; i++) {
                            const k = localStorage.key(i) || '';
                            const v = localStorage.getItem(k) || '';
                            if (v.split('.').length === 3 && v.startsWith('eyJ')) return v;
                        }
                        return null;
                    }"""
                )
                if token_candidate:
                    captured_token = token_candidate

            if captured_token:
                await context.storage_state(path=str(STORAGE_STATE_FILE))
        except Exception as exc:
            logger.error("Gagal menyadap token via Playwright: %s", exc)
        finally:
            await context.close()
            await browser.close()

    return captured_token


async def refresh_if_needed(force: bool = False) -> bool:
    status = await get_jwt_status()
    if not force and status.get("is_valid") and not status.get("needs_refresh"):
        return True

    logger.info("Memulai proses refresh token JWT via Playwright (force=%s)...", force)
    token = await capture_jwt_from_saved_session()
    if not token:
        return False

    async with AsyncSessionLocal() as session:
        await store_jwt_token(session, token, source="PLAYWRIGHT_AUTO")
    logger.info("Token JWT berhasil diperbarui oleh Playwright.")
    return True


async def run_auth_daemon() -> None:
    AUTH_STATE_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("Service Auth Playwright aktif. Memantau masa berlaku JWT Stockbit...")

    # Initial check at boot
    if settings.initial_jwt:
        try:
            async with AsyncSessionLocal() as session:
                await store_jwt_token(session, settings.initial_jwt, source="ENV_INIT")
        except Exception as exc:
            logger.warning("Initial JWT env tidak valid: %s", exc)
    else:
        await refresh_if_needed(force=False)

    r = get_redis()
    pubsub = r.pubsub()
    await pubsub.subscribe(REFRESH_TRIGGER_CHANNEL)

    last_periodic_check = 0.0
    while True:
        try:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=5.0)
            if msg:
                await refresh_if_needed(force=True)

            now = asyncio.get_event_loop().time()
            if now - last_periodic_check >= 120.0:
                last_periodic_check = now
                await refresh_if_needed(force=False)
        except Exception as exc:
            logger.error("Loop auth daemon error: %s", exc)
            await asyncio.sleep(5.0)


if __name__ == "__main__":
    asyncio.run(run_auth_daemon())
