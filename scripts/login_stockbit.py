"""
Helper Login Interaktif Stockbit (Dijalankan di Host Laptop/PC).

Membuka browser Chromium nyata agar pengguna dapat login ke akun Stockbit secara resmi
(termasuk menyelesaikan OTP/verifikasi perangkat bila diminta oleh Stockbit), menunggu
sampai pengguna benar-benar keluar dari halaman `/login` dan API `exodus.stockbit.com`
merespons `200 OK`, lalu menyimpan `data/auth_state/storage_state.json` serta mengirim
token ke Dashboard API (`http://localhost:8080/api/auth/token`).
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import urllib.request

ROOT_DIR = Path(__file__).resolve().parents[1]
AUTH_DIR = ROOT_DIR / "data" / "auth_state"
STORAGE_FILE = AUTH_DIR / "storage_state.json"
API_URL = os.getenv("CAPTURE_API_URL", "http://localhost:8080/api/auth/token")


def _has_valid_saved_session() -> bool:
    if not STORAGE_FILE.exists():
        return False
    try:
        data = json.loads(STORAGE_FILE.read_text(encoding="utf-8"))
        for c in data.get("cookies", []):
            if c.get("name") == "credentialStorage" and len(c.get("value", "")) > 40:
                return True
    except Exception:
        pass
    return False


async def main() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print(
            "Playwright belum terinstal di host. Jalankan: "
            ".\\backend\\.venv\\Scripts\\python.exe -m playwright install chromium"
        )
        return

    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    captured_jwt: str | None = None

    print("=== Stockbit Interactive Session & JWT Capture ===")
    print("1. Jendela browser Chromium akan terbuka ke halaman login Stockbit.")
    print("2. Silakan login sampai berhasil masuk ke halaman utama Stockbit (Stream / Watchlist).")
    print("3. Jendela tidak akan tertutup sebelum Anda benar-benar berhasil login.\n")

    use_existing = _has_valid_saved_session()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            storage_state=str(STORAGE_FILE) if use_existing else None
        )
        page = await context.new_page()

        def handle_response(response) -> None:
            nonlocal captured_jwt
            if captured_jwt:
                return
            # Hanya tangkap token dari endpoint resmi exodus.stockbit.com yang sukses (HTTP 200)
            # dan pastikan pengguna sudah melewati halaman /login!
            if "exodus.stockbit.com" not in response.url or response.status != 200:
                return
            current_url = page.url.lower()
            if "/login" in current_url or "/register" in current_url:
                return
            auth = (
                response.request.headers.get("authorization")
                or response.request.headers.get("Authorization")
            )
            if auth and auth.lower().startswith("bearer ") and len(auth) > 35:
                token_val = auth.split(" ", 1)[1].strip()
                # Utamakan JWT 3-segmen (eyJ...) atau token sesi terautentikasi exodus
                if token_val.startswith("eyJ") or "/stream" in current_url or "/symbol/" in current_url:
                    captured_jwt = token_val

        page.on("response", handle_response)
        await page.goto("https://stockbit.com/login")

        nudged_symbol_page = False
        while not captured_jwt:
            await asyncio.sleep(1.5)
            if captured_jwt:
                break
            current_url = page.url.lower()
            cookies = await context.cookies("https://stockbit.com")
            cred_cookie = next((c["value"] for c in cookies if c["name"] == "credentialStorage"), "")
            is_authenticated = "/stream" in current_url or len(cred_cookie) > 50

            # Hanya pindah ke halaman simbol BBCA jika pengguna benar-benar sudah selesai login
            if (
                not nudged_symbol_page
                and is_authenticated
                and "stockbit.com" in current_url
                and "/login" not in current_url
            ):
                await asyncio.sleep(1.5)
                if not captured_jwt:
                    nudged_symbol_page = True
                    print("[INFO] Login berhasil! Mengambil Bearer Token aktif dari halaman saham BBCA...")
                    try:
                        await page.goto("https://stockbit.com/symbol/BBCA", wait_until="domcontentloaded")
                    except Exception:
                        pass

        # Beri jeda singkat agar seluruh cookie sesi tertulis penuh
        await asyncio.sleep(1.5)
        await context.storage_state(path=str(STORAGE_FILE))
        print(f"\n[SUKSES] Sesi login tersimpan di: {STORAGE_FILE}")
        print(f"[SUKSES] Preview Token: {captured_jwt[:16]}...{captured_jwt[-10:]}")

        # Kirim ke API Docker yang sedang berjalan (coba port 8080 lalu fallback 8001)
        for target_url in [API_URL, "http://localhost:8001/api/auth/token"]:
            try:
                payload = json.dumps(
                    {"token": captured_jwt, "account_label": "Stockbit Playwright Login"}
                ).encode("utf-8")
                req = urllib.request.Request(
                    target_url,
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    print(f"[SUKSES] Token berhasil diaktifkan di Dashboard ({resp.status}) via {target_url}!")
                    break
            except Exception as exc:
                print(f"[WARN] Gagal mengirim ke {target_url}: {exc}")

        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
