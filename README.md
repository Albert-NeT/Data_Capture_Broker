# IDX Data Capture — Stockbit Broker Summary & Dynamic Orderbook Engine

Sistem perekaman (*data capture*) saham Bursa Efek Indonesia (BEI / IDX) berbasis **Multi-Worker Async Python**, **PostgreSQL 16**, **Redis 7**, **Playwright JWT Manager**, serta **Web Monitoring Dashboard (React 19 + Tailwind CSS v4 bergaya TailAdmin)** yang terorkestrasi penuh di dalam **Docker Compose**.

---

## Fitur Utama Sistem

1. **Broker Summary (`Broksum`) — Seluruh Emiten BEI (~900+ Ticker)**
   - **Job 1 — Historical Backfill (`x` Hari Bursa):** Menarik riwayat Broker Summary per tanggal harian (*daily grain*) menggunakan *PostgreSQL Bulk UPSERT* sehingga akumulasi rentang hari berapapun (`1H`, `5H`, `20H`, `x` hari) dapat dijumlahkan instan via SQL tanpa duplikasi data.
   - **Job 2 — Daily Closing / EOD (`18:30 WITA`):** Dijadwalkan otomatis setiap Senin–Jumat pukul `18:30 WITA` (pasar tutup `17:15 WITA`, rilis data Stockbit `18:00–19:00 WITA`). Dilengkapi **Readiness Probe** yang memverifikasi ketersediaan data penutupan hari ini sebelum menarik seluruh ticker, serta *auto-retry* setiap 10 menit bila data belum rilis.
   - **Multi-Worker Optimization & Resume Failed:** Eksekusi paralel menggunakan `httpx` (HTTP/2 *connection pooling*), dikawal *Distributed Sliding-Window Rate Limiter* di Redis dan fitur **Resume Failed Tickers**.

2. **Dynamic Orderbook Capture (`1 Ticker = 1 Tabel`)**
   - **Kedalaman Baris Konfigurabel (`4–6` Baris):** Sesuai kebutuhan efisiensi *storage* & kecepatan injeksi, jumlah baris Bid/Ask diatur lewat `config/config.yaml` (`orderbook.max_levels: 5`, bebas diubah `1–12` langsung dari file maupun Web UI).
   - **Isolasi Skema `orderbook.ob_<ticker>` & Safe `TRUNCATE`:** Setiap ticker disimpan ke tabel mandiri di schema `orderbook` (misal `orderbook.ob_bbca`, `orderbook.ob_bmri`) menggantikan SQLite yang rentan `database is locked`. Dilengkapi *Per-Ticker Pause Lock* (`<80ms`) di Redis sehingga proses `TRUNCATE` pada satu saham tidak pernah mengganggu *worker* yang sedang meng-*inject* saham lainnya.

3. **Running Trade (`Time & Sales`) — Partisi Harian & Analitik HAKA/HAKI**
   - **Partisi Harian PostgreSQL (`public.running_trades`):** Perekaman transaksi *tick-by-tick* dengan *composite primary key* `(trade_date, ticker, trade_number)` dan `ON CONFLICT DO NOTHING` sehingga bebas duplikasi, dilengkapi pembuatan partisi harian otomatis (`running_trades_YYYYMMDD`) dan retensi otomatis (`retention_days`).
   - **Micro-Batching & Isolated WebSocket:** Buffer asinkron menulis secara *bulk* ke database serta memancarkan stream real-time terpisah melalui `/ws/running-trade` dengan mode **Screener HAKA/HAKI**, **Trade Book**, **Whale Alert**, serta **Export CSV / Truncate Partisi**.
   - **Penjadwalan Jam Bursa Akurat (WITA):** Sesi Senin–Kamis (`09:55–13:02` & `14:28–17:16 WITA`) dan khusus Jumat (`09:55–12:32` & `14:58–17:16 WITA`) tersinkronisasi lintas container melalui Redis Pub/Sub command bus.

4. **Autentikasi Hybrid JWT Stockbit**
   - **Playwright Persistent Session (`auth-service`):** Memperbarui Bearer Token JWT secara otomatis sebelum klaim `exp` kedaluwarsa menggunakan profil sesi di `./data/auth_state`.
   - **Manual Paste Token UI:** Mendukung input/paste Bearer Token JWT langsung melalui halaman **Auth JWT & Settings** di Web Dashboard.

5. **Web Monitoring Dashboard (TailAdmin Design)**
   - Dilengkapi *Overview KPI & 14-Day Chart*, *Live WebSocket Activity Feed*, *Broksum Explorer (Net/Gross, All/Foreign/Domestic, Bandar Action Bar)*, *Live Orderbook Viewer & Table Truncate Manager*, *Live Running Trade Tape & HAKA/HAKI Screener*, serta *Dark/Light/System Mode*.

---

## Cara Menjalankan Proyek (Docker — Lintas Perangkat)

Pastikan **Docker Desktop** (Windows/Mac) atau **Docker Engine + Compose** (Linux) sudah aktif:

```bash
# 1. Salin file environment contoh
cp .env.example .env

# 2. Bangun dan jalankan seluruh 6 container di background
docker compose up -d --build

# 3. Buka Web Monitoring Dashboard & Dokumentasi API di browser
# Frontend UI (TailAdmin): http://localhost:8080
# Backend Swagger OpenAPI: http://localhost:8001/docs
```

### Cara Mengisi / Menangkap Token Sesi JWT Stockbit

Pilih salah satu dari dua cara berikut:
- **Cara Cepat (Via Web UI):** Buka `http://localhost:8080/settings`, lalu tempelkan (*paste*) Bearer Token JWT Stockbit Anda (`eyJ...`) dan klik **Validasi & Simpan Token JWT**.
- **Cara Persistent Playwright (Otomatis Refresh):** Jalankan sekali di komputer host:
  ```bash
  pip install playwright
  playwright install chromium
  python scripts/login_stockbit.py
  ```
  Setelah Anda login di jendela Chromium yang terbuka, sesi tersimpan di `data/auth_state/storage_state.json` dan container `auth-service` akan memperbarui JWT secara otomatis.

> **Catatan Demo / Pengujian Offline:** Pada halaman *Broker Summary* dan *Orderbook Capture* tersedia opsi **Gunakan Simulasi Demo bila JWT belum aktif** sehingga seluruh alur *Multi-Worker -> PostgreSQL -> Per-Ticker Orderbook -> Truncate -> Grafik UI* dapat langsung diuji kapan saja meskipun di luar jam bursa.

---

## Konfigurasi File (`config/config.yaml`)

Seluruh parameter operasional dapat diubah melalui `config/config.yaml` atau langsung dari menu **Auth JWT & Settings**:

| Parameter | Default | Keterangan |
| :--- | :---: | :--- |
| `broksum.default_historical_days` | `30` | Jumlah hari bursa historis (`x` hari) pada Job 1 |
| `broksum.eod_cron_wita` | `"30 18 * * 1-5"` | Jadwal otomatis Job 2 EOD (Senin–Jumat 18:30 WITA) |
| `broksum.retention_mode` | `"permanent"` | `permanent` (akumulatif) atau `staging_manual_truncate` |
| `orderbook.max_levels` | `5` | Jumlah baris Bid/Ask Orderbook yang disimpan (rekomendasi 4–6) |
| `orderbook.poll_interval_sec` | `2.0` | Interval perekaman Orderbook pada sesi jam bursa |
| `running_trade.poll_interval_sec` | `1.0` | Interval polling live Running Trade (detik) |
| `running_trade.scope` | `"watchlist"` | Cakupan target Running Trade (`watchlist` atau `all_active`) |
| `running_trade.min_lot` | `1` | Filter minimum lot transaksi Running Trade yang direkam |
| `running_trade.retention_days` | `7` | Umur retensi partisi harian Running Trade (hari) |
| `workers.broksum_concurrency` | `10` | Jumlah *async worker* paralel penarik Broksum |
| `stockbit.rate_limit.max_requests_per_second` | `8` | Batas aman request global per detik ke API Stockbit |

---

## Menjalankan Unit Test Secara Lokal

```bash
# Backend Python Tests
cd backend
python -m venv .venv
# Windows: .venv\Scripts\pip install -r requirements.txt && .venv\Scripts\pytest -v
# Linux/macOS: .venv/bin/pip install -r requirements.txt && .venv/bin/pytest -v

# Frontend Production Build Check
cd ../frontend
npm install
npm run build
```
