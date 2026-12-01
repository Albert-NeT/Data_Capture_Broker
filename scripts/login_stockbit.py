"""
Helper Login Interaktif Stockbit (Dijalankan sekali di Host Laptop/PC).

Membuka browser Chromium nyata agar pengguna dapat login ke akun Stockbit secara resmi
(termasuk menyelesaikan OTP/verifikasi perangkat bila diminta oleh Stockbit), lalu
menyimpan `data/auth_state/storage_state.json` untuk digunakan otomatis oleh Docker
container `auth-service` dan mengirim Bearer JWT langsung ke API lokal.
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


async def main() -> None:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("Playwright belum terinstal di host. Jalankan: pip install playwright && playwright install chromium")
        return

    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    captured_jwt: str | None = None

    print("=== Stockbit Interactive Session & JWT Capture ===")
    print("1. Jendela browser Chromium akan terbuka ke halaman login Stockbit.")
    print("2. Silakan login seperti biasa (termasuk OTP bila diminta).")
    print("3. Begitu token Bearer JWT terdeteksi, sesi akan otomatis disimpan ke data/auth_state/.")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(
            storage_state=str(STORAGE_FILE) if STORAGE_FILE.exists() else None
        )
        page = await context.new_page()

        def handle_request(request) -> None:
            nonlocal captured_jwt
            auth = request.headers.get("authorization") or request.headers.get("Authorization")
            if auth and auth.lower().startswith("bearer ") and len(auth) > 40:
                captured_jwt = auth.split(" ", 1)[1].strip()

        page.on("request", handle_request)
        await page.goto("https://stockbit.com/login")

        while not captured_jwt:
            await asyncio.sleep(1.5)
            if captured_jwt:
                break
            # Cek juga localStorage apabila user sudah berhasil masuk halaman utama Stockbit
            try:
                if "/login" not in page.url:
                    candidate = await page.evaluate(
                        """() => {
                            for (let i = 0; i < localStorage.length; i++) {
                                const k = localStorage.key(i) || '';
                                const v = (localStorage.getItem(k) || '').replace(/^"|"$/g, '');
                                if (v.split('.').length === 3 && v.startsWith('eyJ') && v.length > 60) {
                                    return v;
                                }
                            }
                            return null;
                        }"""
                    )
                    if candidate:
                        captured_jwt = candidate
            except Exception:
                pass

        await context.storage_state(path=str(STORAGE_FILE))
        print(f"\n[SUKSES] Sesi tersimpan di: {STORAGE_FILE}")
        print(f"[SUKSES] Preview JWT: {captured_jwt[:16]}...{captured_jwt[-10:]}")

        # Kirim ke API Docker bila sedang berjalan
        try:
            payload = json.dumps(
                {"token": captured_jwt, "account_label": "Interactive Playwright Login"}
            ).encode("utf-8")
            req = urllib.request.Request(
                API_URL,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                print(f"[SUKSES] Token dikirim ke Dashboard API ({resp.status}).")
        except Exception as exc:
            print(f"[INFO] Server Docker belum aktif ({exc}). Token sudah aman di {STORAGE_FILE}.")

        await context.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
