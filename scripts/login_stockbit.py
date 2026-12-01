"""
Helper Login Interaktif Stockbit (Dijalankan di Host Laptop/PC).

Menggunakan Persistent Browser Context (`data/auth_state/browser_profile`) sehingga Anda
cukup login SEKALI SAJA (tidak perlu login ulang bila skrip dijalankan lagi), lalu mengekstrak
Bearer Token resmi Stockbit dari:
1. Header `Authorization: Bearer ...` pada request `*.stockbit.com` setelah login berhasil,
2. Cookie `credentialStorage` Stockbit, dan
3. `localStorage` / `sessionStorage` Stockbit,
kemudian menyimpannya ke `storage_state.json` dan mengirimkannya ke Dashboard API.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any
import urllib.parse
import urllib.request

ROOT_DIR = Path(__file__).resolve().parents[1]
AUTH_DIR = ROOT_DIR / "data" / "auth_state"
PROFILE_DIR = AUTH_DIR / "browser_profile"
STORAGE_FILE = AUTH_DIR / "storage_state.json"
API_URL = os.getenv("CAPTURE_API_URL", "http://localhost:8080/api/auth/token")


def _find_token_in_obj(obj: Any) -> str | None:
    """Recursively search decoded JSON from cookies/localStorage for Stockbit access token."""
    if isinstance(obj, str):
        s = obj.strip().strip('"')
        if s.startswith("eyJ") and s.count(".") == 2 and len(s) > 60:
            return s
        return None
    if isinstance(obj, dict):
        # Prioritize explicit token keys first
        for key in ("accessToken", "access_token", "jwt", "token", "idToken", "bearer"):
            val = obj.get(key)
            if isinstance(val, str) and len(val.strip()) > 30 and " " not in val.strip():
                return val.strip()
        for v in obj.values():
            found = _find_token_in_obj(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_token_in_obj(item)
            if found:
                return found
    return None


async def _extract_token_from_storage(context: Any, page: Any) -> str | None:
    # 1. Inspect ALL cookies across *.stockbit.com (including `.api.stockbit.com` -> `sb_social_access_token`)
    try:
        cookies = await context.cookies()
        for c in cookies:
            if c.get("name") == "sb_social_access_token" and c.get("value", "").startswith("eyJ"):
                return c["value"].strip()
        for c in cookies:
            if "stockbit" not in c.get("domain", ""):
                continue
            raw_val = urllib.parse.unquote(c.get("value", ""))
            if raw_val.startswith("eyJ") and raw_val.count(".") == 2 and len(raw_val) > 60:
                return raw_val
            if raw_val.startswith("{"):
                try:
                    parsed = json.loads(raw_val)
                    tok = _find_token_in_obj(parsed)
                    if tok:
                        return tok
                except Exception:
                    pass
    except Exception:
        pass

    # 2. Inspect localStorage & sessionStorage
    try:
        storage_dump = await page.evaluate(
            """() => {
                const out = [];
                for (const store of [window.localStorage, window.sessionStorage]) {
                    for (let i = 0; i < store.length; i++) {
                        const k = store.key(i);
                        if (k) out.push([k, store.getItem(k)]);
                    }
                }
                return out;
            }"""
        )
        for _k, raw_v in storage_dump:
            if not raw_v:
                continue
            s = str(raw_v).strip()
            if s.startswith("eyJ") and s.count(".") == 2 and len(s) > 60:
                return s
            if s.startswith("{") or s.startswith("["):
                try:
                    tok = _find_token_in_obj(json.loads(s))
                    if tok:
                        return tok
                except Exception:
                    pass
    except Exception:
        pass

    return None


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
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    captured_jwt: str | None = None
    logged_in_flag = False

    print("=== Stockbit Interactive Session & JWT Capture ===")
    print("1. Jendela Chromium akan terbuka (profil login Anda disimpan otomatis).")
    print("2. Silakan login sampai masuk ke halaman Stream, lalu klik salah satu saham (misal BBCA).")

    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            headless=False,
        )
        page = context.pages[0] if context.pages else await context.new_page()

        def handle_request(request: Any) -> None:
            nonlocal captured_jwt
            if captured_jwt or not logged_in_flag:
                return
            url_l = request.url.lower()
            if "stockbit.com" not in url_l:
                return
            auth = request.headers.get("authorization") or request.headers.get("Authorization")
            if auth and auth.lower().startswith("bearer "):
                candidate = auth.split(" ", 1)[1].strip()
                if candidate.startswith("eyJ") and candidate.count(".") == 2 and len(candidate) > 60:
                    captured_jwt = candidate

        page.on("request", handle_request)
        await page.goto("https://stockbit.com/stream", wait_until="domcontentloaded")

        ticks_since_login = 0
        while not captured_jwt:
            await asyncio.sleep(1.5)
            current_url = page.url.lower()
            cookies = await context.cookies("https://stockbit.com")
            cred_cookie = next((c["value"] for c in cookies if c["name"] == "credentialStorage"), "")

            if (
                "stockbit.com" in current_url
                and "/login" not in current_url
                and "/register" not in current_url
                and ("/stream" in current_url or "/symbol/" in current_url or len(cred_cookie) > 50)
            ):
                logged_in_flag = True
                ticks_since_login += 1

                # Coba ekstrak langsung dari cookie / storage browser
                tok = await _extract_token_from_storage(context, page)
                if tok:
                    captured_jwt = tok
                    break

                # Buka halaman saham BBCA setiap beberapa detik bila belum terpancing request API
                if ticks_since_login in (2, 6, 12) and "/symbol/" not in current_url:
                    print("[INFO] Membuka halaman simbol BBCA untuk menyadap Bearer Token API...")
                    try:
                        await page.goto("https://stockbit.com/symbol/BBCA", wait_until="domcontentloaded")
                    except Exception:
                        pass

        await asyncio.sleep(1.0)
        await context.storage_state(path=str(STORAGE_FILE))
        print(f"\n[SUKSES] Sesi login tersimpan di: {STORAGE_FILE}")
        print(f"[SUKSES] Preview Token: {captured_jwt[:16]}...{captured_jwt[-10:]}")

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


if __name__ == "__main__":
    asyncio.run(main())
