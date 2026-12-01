"""Master Ticker Synchronization (~900+ IDX Equities) from Stockbit & IDX public universe."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.collectors.stockbit_client import stockbit_client
from app.database import AsyncSessionLocal
from app.models import JobRun, Ticker
from app.redis_client import publish_event

# Extended built-in fallback list of active IDX tickers across sectors so local dev/demo works
# even before connecting a live Stockbit session, while live sync populates all ~900+ IDX stocks.
EXTENDED_IDX_SEED: list[tuple[str, str, str]] = [
    ("AADI", "Adaro Andalan Indonesia Tbk.", "Energy"),
    ("ACES", "Aspirasi Hidup Indonesia Tbk.", "Consumer Cyclicals"),
    ("ADMR", "Adaro Minerals Indonesia Tbk.", "Basic Materials"),
    ("AKRA", "AKR Corporindo Tbk.", "Energy"),
    ("ARTO", "Bank Jago Tbk.", "Financials"),
    ("AVIA", "Avia Avian Tbk.", "Basic Materials"),
    ("BDMN", "Bank Danamon Indonesia Tbk.", "Financials"),
    ("BFIN", "BFI Finance Indonesia Tbk.", "Financials"),
    ("BMTR", "Global Mediacom Tbk.", "Consumer Cyclicals"),
    ("BNGA", "Bank CIMB Niaga Tbk.", "Financials"),
    ("BRMS", "Bumi Resources Minerals Tbk.", "Basic Materials"),
    ("BSDE", "Bumi Serpong Damai Tbk.", "Properties & Real Estate"),
    ("BUMI", "Bumi Resources Tbk.", "Energy"),
    ("CLEO", "Sariguna Primatirta Tbk.", "Consumer Non-Cyclicals"),
    ("CMRY", "Cisarua Mountain Dairy Tbk.", "Consumer Non-Cyclicals"),
    ("CTRA", "Ciputra Development Tbk.", "Properties & Real Estate"),
    ("CUAN", "Petrindo Jaya Kreasi Tbk.", "Energy"),
    ("DEWA", "Darma Henwa Tbk.", "Energy"),
    ("DSNG", "Dharma Satya Nusantara Tbk.", "Consumer Non-Cyclicals"),
    ("ELSA", "Elnusa Tbk.", "Energy"),
    ("EMTK", "Elang Mahkota Teknologi Tbk.", "Technology"),
    ("ENRG", "Energi Mega Persada Tbk.", "Energy"),
    ("ERAA", "Erajaya Swasembada Tbk.", "Consumer Cyclicals"),
    ("ESSA", "ESSA Industries Indonesia Tbk.", "Basic Materials"),
    ("GGRM", "Gudang Garam Tbk.", "Consumer Non-Cyclicals"),
    ("GJTL", "Gajah Tunggal Tbk.", "Consumer Cyclicals"),
    ("HEAL", "Medikaloka Hermina Tbk.", "Healthcare"),
    ("HMSP", "HM Sampoerna Tbk.", "Consumer Non-Cyclicals"),
    ("HRUM", "Harum Energy Tbk.", "Energy"),
    ("INDY", "Indika Energy Tbk.", "Energy"),
    ("INKP", "Indah Kiat Pulp & Paper Tbk.", "Basic Materials"),
    ("INTP", "Indocement Tunggal Prakarsa Tbk.", "Basic Materials"),
    ("JPFA", "Japfa Comfeed Indonesia Tbk.", "Consumer Non-Cyclicals"),
    ("JSMR", "Jasa Marga (Persero) Tbk.", "Infrastructures"),
    ("MAPA", "Map Aktif Adiperkasa Tbk.", "Consumer Cyclicals"),
    ("MAPI", "Mitra Adiperkasa Tbk.", "Consumer Cyclicals"),
    ("MBMA", "Merdeka Battery Materials Tbk.", "Basic Materials"),
    ("MIKA", "Mitra Keluarga Karyasehat Tbk.", "Healthcare"),
    ("MNCN", "Media Nusantara Citra Tbk.", "Consumer Cyclicals"),
    ("MTEL", "Dayamitra Telekomunikasi Tbk.", "Infrastructures"),
    ("MYOR", "Mayora Indah Tbk.", "Consumer Non-Cyclicals"),
    ("NCKL", "Trimegah Bangun Persada Tbk.", "Basic Materials"),
    ("NISP", "Bank OCBC NISP Tbk.", "Financials"),
    ("PANI", "Pantai Indah Kapuk Dua Tbk.", "Properties & Real Estate"),
    ("PNBN", "Bank Pan Indonesia Tbk.", "Financials"),
    ("PNLF", "Panin Financial Tbk.", "Financials"),
    ("PWON", "Pakuwon Jati Tbk.", "Properties & Real Estate"),
    ("RAJA", "Rukun Raharja Tbk.", "Energy"),
    ("SCMA", "Surya Citra Media Tbk.", "Consumer Cyclicals"),
    ("SIDO", "Industri Jamu Dan Farmasi Sido Muncul Tbk.", "Healthcare"),
    ("SILO", "Siloam International Hospitals Tbk.", "Healthcare"),
    ("SMGR", "Semen Indonesia (Persero) Tbk.", "Basic Materials"),
    ("SMRA", "Summarecon Agung Tbk.", "Properties & Real Estate"),
    ("SRTG", "Saratoga Investama Sedaya Tbk.", "Financials"),
    ("SSIA", "Surya Semesta Internusa Tbk.", "Infrastructures"),
    ("TAPG", "Triputra Agro Persada Tbk.", "Consumer Non-Cyclicals"),
    ("TBIG", "Tower Bersama Infrastructure Tbk.", "Infrastructures"),
    ("TINS", "Timah Tbk.", "Basic Materials"),
    ("TKIM", "Pabrik Kertas Tjiwi Kimia Tbk.", "Basic Materials"),
    ("TOWR", "Sarana Menara Nusantara Tbk.", "Infrastructures"),
    ("TPIA", "Chandra Asri Pacific Tbk.", "Basic Materials"),
    ("ULTJ", "Ultra Jaya Milk Industry Tbk.", "Consumer Non-Cyclicals"),
    ("WIFI", "Solusi Sinergi Digital Tbk.", "Technology"),
    ("WIKA", "Wijaya Karya (Persero) Tbk.", "Infrastructures"),
]


async def _fetch_idx_public_tickers() -> list[dict[str, Any]]:
    """Secondary fallback via IDX public stock screener endpoint if reachable."""
    url = "https://www.idx.co.id/primary/StockData/GetSecuritiesStock?start=0&length=1200&code=&sector=&board="
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.get(
                url,
                headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"},
            )
            if resp.status_code == 200:
                payload = resp.json()
                rows = payload.get("data") or []
                out = []
                for r in rows:
                    code = str(r.get("Code") or "").strip().upper()
                    if len(code) == 4 and code.isalpha():
                        out.append(
                            {
                                "ticker": code,
                                "company_name": str(r.get("Name") or code)[:200],
                                "sector": str(r.get("Sector") or "IDX Equity")[:100],
                                "board": str(r.get("ListingBoard") or "Utama")[:40],
                            }
                        )
                return out
    except Exception:
        pass
    return []


async def sync_master_tickers(triggered_by: str = "MANUAL") -> dict[str, Any]:
    """Synchronize full IDX stock ticker list into `public.tickers` using PostgreSQL UPSERT."""
    run_id = uuid.uuid4()
    async with AsyncSessionLocal() as session:
        job = JobRun(
            id=run_id,
            job_type="TICKER_SYNC",
            status="RUNNING",
            triggered_by=triggered_by,
            parameters={},
        )
        session.add(job)
        await session.commit()

    await publish_event("TICKER_SYNC_STARTED", "Memulai sinkronisasi master seluruh ticker BEI...", "info")

    fetched = await stockbit_client.fetch_all_idx_tickers()
    source_used = "STOCKBIT_API"
    if not fetched:
        fetched = await _fetch_idx_public_tickers()
        source_used = "IDX_PUBLIC"
    if not fetched:
        fetched = [
            {"ticker": code, "company_name": name, "sector": sector, "board": "Utama"}
            for code, name, sector in EXTENDED_IDX_SEED
        ]
        source_used = "BUILTIN_SEED"

    now = datetime.now(timezone.utc)
    values = [
        {
            "ticker": item["ticker"],
            "company_name": item["company_name"],
            "sector": item.get("sector") or "General",
            "board": item.get("board") or "Utama",
            "is_active": True,
            "last_synced_at": now,
        }
        for item in fetched
    ]

    async with AsyncSessionLocal() as session:
        if values:
            stmt = pg_insert(Ticker).values(values)
            stmt = stmt.on_conflict_do_update(
                index_elements=[Ticker.ticker],
                set_={
                    "company_name": stmt.excluded.company_name,
                    "sector": stmt.excluded.sector,
                    "board": stmt.excluded.board,
                    "is_active": True,
                    "last_synced_at": now,
                },
            )
            await session.execute(stmt)

        total_count = await session.scalar(select(func.count()).select_from(Ticker))
        job_row = await session.get(JobRun, run_id)
        if job_row:
            job_row.status = "COMPLETED"
            job_row.total_tasks = len(values)
            job_row.success_tasks = len(values)
            job_row.notes = f"Synced {len(values)} tickers via {source_used}. Total DB tickers: {total_count}"
            job_row.finished_at = now
        await session.commit()

    await publish_event(
        "TICKER_SYNC_COMPLETED",
        f"Sinkronisasi selesai ({source_used}): {total_count} emiten aktif di database.",
        "success",
        {"synced": len(values), "total_tickers": total_count, "source": source_used},
    )
    return {"job_run_id": str(run_id), "source": source_used, "total_tickers": total_count}
